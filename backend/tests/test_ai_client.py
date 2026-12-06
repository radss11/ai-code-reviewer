import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import ai_client
from ai_client import (
    _drain, attach_code, cache_key, fallback, make_batches, next_reset,
    normalize, prepare_files, should_review, stream_batch,
)


# ---------- file filtering ----------
def test_should_review_accepts_normal_source_file():
    assert should_review({"filename": "app/main.py", "patch": "@@ -1 +1 @@"})


def test_should_review_skips_files_without_patch():
    assert not should_review({"filename": "image.png"})
    assert not should_review({"filename": "app/main.py", "patch": ""})


def test_should_review_skips_lockfiles_minified_and_vendored():
    patch = "@@ -1 +1 @@"
    for name in ["package-lock.json", "web/yarn.lock", "static/app.min.js",
                 "node_modules/x/index.js", "src/vendor/lib.py", "logo.svg"]:
        assert not should_review({"filename": name, "patch": patch}), name


def test_prepare_files_truncates_huge_patches():
    big = "x" * (ai_client.MAX_PATCH_CHARS + 500)
    out = prepare_files([{"filename": "a.py", "patch": big}])
    assert len(out) == 1
    assert out[0]["patch"].endswith("[diff truncated]")
    assert len(out[0]["patch"]) < len(big)


def test_prepare_files_drops_unreviewable_files():
    files = [{"filename": "a.py", "patch": "p"},
             {"filename": "poetry.lock", "patch": "p"}]
    assert [f["filename"] for f in prepare_files(files)] == ["a.py"]


def test_prepare_files_adds_numbered_diff_and_line_map():
    out = prepare_files([{"filename": "a.py", "patch": "@@ -1 +1,2 @@\n a\n+b"}])
    assert out[0]["lines"] == {1: "a", 2: "b"}
    assert "    2 +b" in out[0]["numbered"]


# ---------- cache key ----------
def test_cache_key_is_stable_and_content_sensitive():
    assert cache_key("a.py", "patch") == cache_key("a.py", "patch")
    assert cache_key("a.py", "patch") != cache_key("a.py", "patch2")
    assert cache_key("a.py", "patch") != cache_key("b.py", "patch")


# ---------- batching ----------
def test_make_batches_respects_file_limit(monkeypatch):
    monkeypatch.setattr(ai_client, "MAX_BATCH_FILES", 2)
    files = [{"filename": f"f{i}.py", "patch": "x"} for i in range(5)]
    batches = make_batches(files)
    assert [len(b) for b in batches] == [2, 2, 1]


def test_make_batches_respects_size_limit(monkeypatch):
    monkeypatch.setattr(ai_client, "MAX_BATCH_CHARS", 100)
    files = [{"filename": f"f{i}.py", "patch": "x" * 60} for i in range(3)]
    assert [len(b) for b in make_batches(files)] == [1, 1, 1]


def test_make_batches_empty():
    assert make_batches([]) == []


# ---------- streaming parser ----------
def _obj(name, verdict="approved"):
    return ('{"filename": "%s", "summary": "s", "issues": [], "verdict": "%s"}'
            % (name, verdict))


def test_drain_extracts_complete_objects_in_order():
    items, rest = _drain(_obj("a.py") + "\n" + _obj("b.py"), {"a.py", "b.py"})
    assert [n for n, _ in items] == ["a.py", "b.py"]
    assert rest == ""


def test_drain_keeps_incomplete_object_for_next_chunk():
    text = _obj("a.py") + '\n{"filename": "b.py", "summ'
    items, rest = _drain(text, {"a.py", "b.py"})
    assert [n for n, _ in items] == ["a.py"]
    assert rest.startswith('{"filename": "b.py"')
    items2, rest2 = _drain(rest + 'ary": "s", "issues": [], "verdict": "approved"}',
                           {"a.py", "b.py"})
    assert [n for n, _ in items2] == ["b.py"]
    assert rest2 == ""


def test_drain_ignores_unknown_filenames():
    items, _ = _drain(_obj("evil.py"), {"a.py"})
    assert items == []


def test_drain_accepts_reviews_wrapper():
    wrapped = '{"reviews": [%s, %s]}' % (_obj("a.py"), _obj("b.py"))
    items, _ = _drain(wrapped, {"a.py", "b.py"})
    assert [n for n, _ in items] == ["a.py", "b.py"]


def test_drain_handles_text_without_json():
    assert _drain("no json here", {"a.py"}) == ([], "")


# ---------- normalization ----------
def test_normalize_fixes_invalid_verdict_and_issues():
    out = normalize({"summary": "s", "issues": "oops", "verdict": "maybe"}, "a.py")
    assert out == {"filename": "a.py", "summary": "s", "issues": [],
                   "verdict": "needs_changes"}


def test_normalize_cleans_issues():
    raw = {"summary": "s", "verdict": "critical", "issues": [
        {"severity": "high", "line": "12", "comment": " c "},
        {"severity": "bogus", "line": None, "comment": "d"},
        {"comment": ""},
        "junk",
    ]}
    out = normalize(raw, "a.py")
    assert out["issues"] == [
        {"severity": "high", "line": 12, "comment": "c"},
        {"severity": "low", "line": None, "comment": "d"},
    ]
    assert out["verdict"] == "critical"


def test_attach_code_validates_lines_and_fills_code():
    review = {"issues": [
        {"severity": "low", "line": 2, "comment": "c"},
        {"severity": "low", "line": 99, "comment": "d"},
        {"severity": "low", "line": None, "comment": "e"},
    ]}
    out = attach_code(review, {2: "new"})
    assert [(i["line"], i["code"]) for i in out["issues"]] == [(2, "new"), (None, ""), (None, "")]


def test_fallback_shape():
    fb = fallback("a.py")
    assert fb["filename"] == "a.py" and fb["issues"] == []
    assert fb["verdict"] == "needs_changes"


# ---------- quota reset time ----------
def test_next_reset_is_next_midnight_pacific():
    r = next_reset()
    assert r.tzinfo is not None
    assert r > datetime.now(ZoneInfo("America/Los_Angeles"))
    assert r.hour == 0 and r.minute == 0


# ---------- mock mode (no network, no quota) ----------
def _no_sleep(monkeypatch):
    async def no_sleep(_):
        return None
    monkeypatch.setattr(ai_client.asyncio, "sleep", no_sleep)


def test_stream_batch_mock_mode_yields_one_review_per_file(monkeypatch):
    monkeypatch.setattr(ai_client, "MOCK_LLM", True)
    _no_sleep(monkeypatch)

    batch = [{"filename": "a.py", "patch": "p"}, {"filename": "b.py", "patch": "p"}]

    async def collect():
        return [item async for item in stream_batch(batch)]

    results = asyncio.run(collect())
    assert [n for n, _ in results] == ["a.py", "b.py"]
    assert all(r["verdict"] == "approved" for _, r in results)


def test_stream_batch_mock_mode_attaches_real_code_for_line(monkeypatch):
    monkeypatch.setattr(ai_client, "MOCK_LLM", True)
    _no_sleep(monkeypatch)

    batch = prepare_files([{"filename": "a.py", "patch": "@@ -1 +1,2 @@\n a\n+b"}])

    async def collect():
        return [item async for item in stream_batch(batch)]

    (_, review), = asyncio.run(collect())
    issue = review["issues"][0]
    assert issue["line"] == 1 and issue["code"] == "a"