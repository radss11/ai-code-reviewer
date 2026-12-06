from report import build_markdown

REVIEWS = [
    {"pr_url": "u", "filename": "a.py", "summary": "s", "verdict": "critical",
     "issues": [{"severity": "low", "line": 3, "code": "x = 1", "comment": "c1"},
                {"severity": "high", "line": None, "code": "", "comment": "c2"}]},
    {"pr_url": "u", "filename": "b.py", "summary": "t", "verdict": "approved", "issues": []},
]


def test_empty_reviews():
    assert "No reviews found" in build_markdown("u", [])


def test_summary_counts_and_worst_verdict():
    md = build_markdown("u", REVIEWS)
    assert "**Files reviewed:** 2" in md
    assert "**Findings:** 2" in md
    assert "**Overall verdict:** critical" in md


def test_issues_sorted_by_severity_and_show_location():
    md = build_markdown("u", REVIEWS)
    assert md.index("c2") < md.index("c1")
    assert "(line 3)" in md and "(file)" in md


def test_clean_file_says_no_issues():
    assert "No issues found." in build_markdown("u", REVIEWS)