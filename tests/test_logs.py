"""Unit tests of log cleaning and smart truncation."""

from __future__ import annotations

from pathlib import Path

import pytest

from ci_doctor.logs import MAX_LINE_LENGTH, clean_log, find_error_lines, truncate_log

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def pytest_log() -> str:
    return (FIXTURES / "pytest_failure.log").read_text(encoding="utf-8")


# ---------------------------------------------------------------- cleaning


def test_clean_removes_timestamps_bom_and_ansi():
    raw = "﻿2026-12-01T10:00:05.1234567Z \x1b[31mFAILED\x1b[0m test_x\n2026-12-01T10:00:06Z ok"

    assert clean_log(raw) == ["FAILED test_x", "ok"]


def test_clean_cuts_huge_lines():
    (line,) = clean_log("x" * 5000)

    assert len(line) < MAX_LINE_LENGTH + 30
    assert line.endswith("[line truncated]")


# ---------------------------------------------------------------- detection


@pytest.mark.parametrize(
    ("line", "label"),
    [
        ("##[error]Process completed with exit code 1.", "github-error"),
        ("Process completed with exit code 2.", "exit code"),
        ("Traceback (most recent call last):", "traceback"),
        ("FAILED tests/test_a.py::test_b - assert 1 == 2", "FAILED"),
        (" FAIL  src/app.test.ts", "FAILED"),
        ("--- FAIL: TestParse (0.00s)", "FAILED"),
        ("tests/test_auth.py:42: AssertionError", "AssertionError"),
        ("ModuleNotFoundError: No module named 'requests'", "exception"),
        ("java.lang.NullPointerException", "exception"),
        ("src/main.rs:3:5: error[E0425]: cannot find value", "error"),
        ("npm ERR! code ERESOLVE", "error"),
        ("[ERROR] Failed to execute goal", "error"),
        ("fatal: repository not found", "fatal"),
        ("The job running on runner X has exceeded the maximum execution time", None),
        ("Error: The operation was canceled. timed out after 360 minutes", "timeout"),
    ],
)
def test_error_patterns(line: str, label: str | None):
    hits, labels = find_error_lines([line])

    if label is None:
        assert hits == []
    else:
        assert hits == [0]
        assert label in labels


@pytest.mark.parametrize(
    "line",
    [
        "Successfully installed app-0.1.0",
        "0 errors, 0 warnings",
        "exit code 0",
        "Collecting error-reporting-lib==1.0",
        "tests/test_errors.py ........",
    ],
)
def test_benign_lines_are_not_errors(line: str):
    assert find_error_lines([line]) == ([], [])


# ---------------------------------------------------------------- truncation


def test_short_log_is_kept_whole():
    raw = "step 1\nError: boom\nstep 3"

    result = truncate_log(raw, max_lines=10)

    assert not result.truncated
    assert result.text == "step 1\nError: boom\nstep 3"
    assert result.kept_lines == result.total_lines == 3
    assert result.error_lines == [2]


def test_real_log_keeps_the_failure_and_respects_budget(pytest_log: str):
    result = truncate_log(pytest_log, max_lines=120)

    assert result.truncated
    assert result.total_lines > 800
    assert result.kept_lines <= 120
    # The useful parts survive...
    assert "def test_login_rejects_bad_password(client):" in result.text
    assert "E       assert 200 == 401" in result.text
    assert "FAILED tests/test_auth.py::test_login_rejects_bad_password" in result.text
    assert "##[error]Process completed with exit code 1." in result.text
    # ...the dependency noise does not, and the skip is announced.
    assert "Collecting package-200" not in result.text
    assert "lines omitted] ..." in result.text
    assert {"FAILED", "AssertionError", "github-error"} <= set(result.matched_keywords)


def test_gap_markers_count_skipped_lines():
    lines = [f"line {i}" for i in range(100)]
    lines[50] = "Error: boom"

    result = truncate_log("\n".join(lines), max_lines=30, before=2, after=2, tail=4)

    assert result.text.splitlines() == [
        "... [48 lines omitted] ...",
        "line 48",
        "line 49",
        "Error: boom",
        "line 51",
        "line 52",
        "... [43 lines omitted] ...",
        "line 96",
        "line 97",
        "line 98",
        "line 99",
    ]


def test_first_and_last_errors_win_when_budget_is_tight():
    lines = [f"noise {i}" for i in range(1000)]
    for i in range(100, 900, 50):
        lines[i] = f"Error: failure #{i}"

    result = truncate_log("\n".join(lines), max_lines=40, before=5, after=5, tail=0)

    assert result.kept_lines <= 40
    assert "Error: failure #100" in result.text  # first: often the root cause
    assert "Error: failure #850" in result.text  # last: often the summary


def test_narrow_window_used_when_wide_one_does_not_fit():
    lines = [f"noise {i}" for i in range(500)]
    lines[100] = "Error: first"
    lines[300] = "Error: second"

    result = truncate_log("\n".join(lines), max_lines=30, before=12, after=12, tail=0)

    assert "Error: first" in result.text
    assert "Error: second" in result.text
    assert result.kept_lines <= 30


def test_single_line_kept_when_only_room_for_one():
    lines = [f"noise {i}" for i in range(100)]
    lines[10], lines[60] = "Error: a", "Error: b"

    result = truncate_log("\n".join(lines), max_lines=6, before=3, after=3, tail=0)

    assert "Error: a" in result.text
    assert "Error: b" in result.text


def test_log_without_errors_keeps_the_end():
    raw = "\n".join(f"line {i}" for i in range(1000))

    result = truncate_log(raw, max_lines=50)

    assert result.matched_keywords == []
    assert result.kept_lines == 50
    assert result.text.endswith("line 999")
    assert result.text.startswith("... [950 lines omitted] ...")
