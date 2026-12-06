import asyncio
import hashlib
import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from google import genai
from google.genai import types

import database as db
from diffmap import parse_patch

load_dotenv()

MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite")
DAILY_LIMIT = int(os.getenv("GEMINI_DAILY_LIMIT", "15"))
MOCK_LLM = os.getenv("MOCK_LLM", "false").lower() == "true"
PROMPT_VERSION = "v4"          # bump when the prompt changes (invalidates the cache)

MAX_PATCH_CHARS = 30_000
MAX_BATCH_CHARS = 80_000
MAX_BATCH_FILES = 15
PT = ZoneInfo("America/Los_Angeles")   # Gemini daily quota resets at midnight Pacific

SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock",
              "Pipfile.lock", "go.sum", "Cargo.lock"}
SKIP_SUFFIXES = (".lock", ".min.js", ".min.css", ".map", ".svg", ".png", ".jpg",
                 ".jpeg", ".gif", ".ico", ".pdf", ".woff", ".woff2")
SKIP_DIRS = ("node_modules/", "vendor/", "dist/", "build/", ".venv/")

_client = None


class QuotaExhausted(Exception):
    def __init__(self, resume_at):
        super().__init__("Gemini quota exhausted")
        self.resume_at = resume_at


def get_client():
    global _client
    if _client is None:
        _client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
    return _client


def pt_today():
    return datetime.now(PT).date()


def next_reset():
    tomorrow = datetime.now(PT) + timedelta(days=1)
    return tomorrow.replace(hour=0, minute=0, second=5, microsecond=0)


# ---------- preparation ----------
def should_review(f: dict) -> bool:
    name = f["filename"]
    if not f.get("patch"):
        return False
    if name.rsplit("/", 1)[-1] in SKIP_NAMES or name.endswith(SKIP_SUFFIXES):
        return False
    return not any(name.startswith(d) or f"/{d}" in name for d in SKIP_DIRS)


def prepare_files(files: list) -> list:
    out = []
    for f in files:
        if not should_review(f):
            continue
        patch = f["patch"]
        if len(patch) > MAX_PATCH_CHARS:
            patch = patch[:MAX_PATCH_CHARS] + "\n... [diff truncated]"
        numbered, lines = parse_patch(patch)
        out.append({"filename": f["filename"], "patch": patch,
                    "numbered": numbered, "lines": lines})
    return out


def cache_key(filename: str, patch: str) -> str:
    raw = f"{MODEL}|{PROMPT_VERSION}|{filename}|{patch}"
    return hashlib.sha256(raw.encode()).hexdigest()


def make_batches(files: list) -> list:
    batches, cur, size = [], [], 0
    for f in files:
        n = len(f["patch"])
        if cur and (size + n > MAX_BATCH_CHARS or len(cur) >= MAX_BATCH_FILES):
            batches.append(cur)
            cur, size = [], 0
        cur.append(f)
        size += n
    if cur:
        batches.append(cur)
    return batches


# ---------- prompt ----------
INSTRUCTIONS = """You are a senior software engineer doing a code review.
Review each file diff below. Report only real bugs, security problems and significant
design issues. Do not report style nitpicks.

In each diff, every added or unchanged line starts with its line number in the new file.
Removed lines (starting with "-") have no number. Report each issue's "line" as the integer
line number shown for the offending line. Use null only if the issue cannot be tied to a
numbered line."""

OUTPUT_FORMAT = """Output one JSON object per file, one after another, in the same order as the files above.
Do not wrap them in an array, do not use markdown fences, and write no other text.
Each object must have exactly this structure:
{"filename": "<exact filename from the FILE header>", "summary": "one line summary of what changed", "issues": [{"severity": "high|medium|low", "line": 12, "comment": "what the issue is and how to fix it"}], "verdict": "approved|needs_changes|critical"}"""


def build_prompt(batch: list) -> str:
    parts = "\n\n".join(f"### FILE: {f['filename']}\n{f.get('numbered', f['patch'])}"
                        for f in batch)
    return f"{INSTRUCTIONS}\n\n{parts}\n\n{OUTPUT_FORMAT}"


# ---------- result handling ----------
def fallback(filename: str) -> dict:
    return {"filename": filename, "summary": "Could not parse AI response",
            "issues": [], "verdict": "needs_changes"}


def clean_issue(i):
    if not isinstance(i, dict):
        return None
    sev = i.get("severity")
    sev = sev if sev in ("high", "medium", "low") else "low"
    line = i.get("line")
    if isinstance(line, str) and line.strip().isdigit():
        line = int(line.strip())
    if isinstance(line, bool) or not isinstance(line, int):
        line = None
    comment = str(i.get("comment", "")).strip()
    return {"severity": sev, "line": line, "comment": comment} if comment else None


def normalize(item: dict, filename: str) -> dict:
    raw_issues = item.get("issues")
    issues = [c for c in map(clean_issue, raw_issues) if c] \
        if isinstance(raw_issues, list) else []
    verdict = item.get("verdict")
    return {
        "filename": filename,
        "summary": str(item.get("summary", "")),
        "issues": issues,
        "verdict": verdict if verdict in ("approved", "needs_changes", "critical")
        else "needs_changes",
    }


def attach_code(review: dict, lines: dict) -> dict:
    """Validate each line number against the diff and fill in the real code text."""
    for i in review["issues"]:
        if i["line"] not in lines:
            i["line"] = None
        i["code"] = lines[i["line"]] if i["line"] is not None else ""
    return review


def _drain(buf: str, names: set):
    """Pull every complete JSON object out of a growing text buffer.
    Returns (items, leftover_buffer)."""
    dec = json.JSONDecoder()
    items = []
    while True:
        start = buf.find("{")
        if start == -1:
            return items, ""
        try:
            obj, end = dec.raw_decode(buf, start)
        except json.JSONDecodeError:
            return items, buf[start:]      # incomplete object: wait for more text
        buf = buf[end:]
        if isinstance(obj, dict) and "reviews" in obj:
            objs = obj["reviews"] if isinstance(obj["reviews"], list) else []
        else:
            objs = [obj]
        for o in objs:
            if isinstance(o, dict) and o.get("filename") in names:
                items.append((o["filename"], normalize(o, o["filename"])))


# ---------- LLM (streaming) ----------
async def stream_batch(batch: list):
    """Async generator: yields (filename, review) as each file's review completes."""
    names = {f["filename"] for f in batch}
    by_name = {f["filename"]: f for f in batch}

    if MOCK_LLM:
        for f in batch:
            await asyncio.sleep(1.5)       # makes streaming visible in mock mode
            lines = f.get("lines", {})
            issues = []
            if lines:
                issues = [{"severity": "low", "line": min(lines),
                           "comment": "[mock] sample finding"}]
            review = {"filename": f["filename"], "summary": "[mock] review",
                      "issues": issues, "verdict": "approved"}
            yield f["filename"], attach_code(review, lines)
        return

    prompt = build_prompt(batch)
    for attempt in range(3):
        allowed = await asyncio.to_thread(db.try_consume_quota, pt_today(), DAILY_LIMIT)
        if not allowed:
            raise QuotaExhausted(next_reset())

        yielded, buf = False, ""
        try:
            stream = await get_client().aio.models.generate_content_stream(
                model=MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.2),
            )
            async for chunk in stream:
                buf += chunk.text or ""
                items, buf = _drain(buf, names)
                for name, review in items:
                    yielded = True
                    yield name, attach_code(review, by_name[name].get("lines", {}))
            return
        except Exception as e:
            if yielded:
                raise                      # mid-stream failure: job can be re-triggered
            msg = str(e)
            if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                if attempt == 2:
                    await asyncio.to_thread(db.mark_quota_exhausted, pt_today(), DAILY_LIMIT)
                    raise QuotaExhausted(next_reset())
                await asyncio.sleep(20 * (attempt + 1))
            elif ("503" in msg or "UNAVAILABLE" in msg) and attempt < 2:
                await asyncio.sleep(5 * (attempt + 1))
            else:
                raise