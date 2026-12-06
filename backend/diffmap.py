import re

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def parse_patch(patch: str):
    """Number a GitHub patch by new-file line.

    Returns (numbered_text, lines) where lines maps new-file line number -> code text.
    Added and context lines get a number; removed lines do not.
    """
    out = []
    lines = {}
    new_no = None
    for raw in patch.rstrip("\n").split("\n"):
        m = HUNK_RE.match(raw)
        if m:
            new_no = int(m.group(1))
            out.append(raw)
            continue
        if new_no is None or raw.startswith("\\"):   # before first hunk / "No newline" marker
            out.append(raw)
            continue
        if raw.startswith("-"):
            out.append("      " + raw)
            continue
        lines[new_no] = raw[1:]
        out.append(f"{new_no:>5} {raw}")
        new_no += 1
    return "\n".join(out), lines