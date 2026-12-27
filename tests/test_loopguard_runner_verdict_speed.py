"""`runner_verdict` reads mostly-blank test output in linear time (#459).

`_RUN_FAILED_RE` and `_RUN_PASSED_RE` are matched with `re.MULTILINE`. Alternatives that began
with `^\\s*` let `\\s` run past the newline into all following blank lines, from each line
start, so a result of 20,000 newlines took seconds. The leading whitespace is now
`[^\\S\\n]*` (spaces, tabs, `\\r`, Unicode spaces, but never a newline).
"""
import time

import pytest

from tokeneconomizer.loopguard import turn


@pytest.mark.parametrize("text", [
    "\n" * 20000,
    " \n" * 10000,
    "\u00a0\n" * 10000,
    "\r\r\n" * 6666,
], ids=["newlines", "spaces", "nbsp", "carriage-returns"])
def test_blank_output_is_not_quadratic(text):
    """The issue's inputs: all verdicts are None and each call finishes in milliseconds."""
    start = time.perf_counter()
    assert turn.runner_verdict(text) is None
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize("out, verdict", [
    ("\u00a0\u00a0Tests  3 failed\n", True),
    ("\u00a0\u00a0Tests  3 passed\n", False),
    ("\r  1 failed\n", True),
    ("\r  6 passed (20.1s)\n", False),
    ("   1 failing\n", True),
    ("  2 passing\n", False),
    ("\tTests 4 failed\n", True),
    ("\tTests 4 passed\n", False),
])
def test_whitespace_that_is_not_a_newline_before_a_summary_still_matches(out, verdict):
    """`[ \\t]` would drop the Unicode-space and `\\r`-overwritten summaries the old `\\s*` read."""
    assert turn.runner_verdict(out) is verdict


def test_a_summary_after_blank_lines_is_still_found_quickly():
    start = time.perf_counter()
    assert turn.runner_verdict("\n" * 20000 + "  Tests  3 failed\n") is True
    assert time.perf_counter() - start < 1
