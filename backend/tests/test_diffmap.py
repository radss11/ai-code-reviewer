from diffmap import parse_patch

PATCH = "@@ -1,3 +1,4 @@\n import os\n-old\n+new\n+added\n tail"


def test_numbers_added_and_context_lines_only():
    numbered, lines = parse_patch(PATCH)
    assert lines == {1: "import os", 2: "new", 3: "added", 4: "tail"}
    assert "    2 +new" in numbered
    assert "-old" in numbered           # removed line kept, but unnumbered


def test_second_hunk_restarts_numbering():
    _, lines = parse_patch("@@ -1,1 +1,1 @@\n a\n@@ -10,2 +20,2 @@\n b\n+c")
    assert lines == {1: "a", 20: "b", 21: "c"}


def test_no_newline_marker_is_ignored():
    _, lines = parse_patch("@@ -1 +1 @@\n+x\n\\ No newline at end of file")
    assert lines == {1: "x"}


def test_text_before_first_hunk_is_not_numbered():
    _, lines = parse_patch("junk line\n@@ -1 +1 @@\n+x")
    assert lines == {1: "x"}