SEV_ORDER = {"high": 0, "medium": 1, "low": 2}
VERDICT_ORDER = {"critical": 0, "needs_changes": 1, "approved": 2}


def build_markdown(pr_url: str, reviews: list) -> str:
    out = [f"# Code review: {pr_url}", ""]
    if not reviews:
        out.append("No reviews found.")
        return "\n".join(out) + "\n"

    total = sum(len(r.get("issues") or []) for r in reviews)
    worst = min((r.get("verdict", "needs_changes") for r in reviews),
                key=lambda v: VERDICT_ORDER.get(v, 1))
    out += [f"**Files reviewed:** {len(reviews)}  ",
            f"**Findings:** {total}  ",
            f"**Overall verdict:** {worst}", ""]

    for r in reviews:
        out += [f"## `{r['filename']}`: {r.get('verdict', '')}", "", r.get("summary") or "", ""]
        issues = sorted(r.get("issues") or [],
                        key=lambda i: SEV_ORDER.get(i.get("severity"), 3))
        for i in issues:
            line = i.get("line")
            where = f"line {line}" if isinstance(line, int) else "file"
            out.append(f"- **[{i.get('severity', 'low')}]** ({where}) {i.get('comment', '')}")
            code = i.get("code") or (line if isinstance(line, str) else "")
            if code:
                code = code.replace("```", "'''")
                out += ["", "  ```", f"  {code}", "  ```", ""]
        if not issues:
            out.append("No issues found.")
        out.append("")
    return "\n".join(out)