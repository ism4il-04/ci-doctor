"""Unit tests of the rule-based classification and flakiness detection."""

from __future__ import annotations

from pathlib import Path

import pytest

from ci_doctor.classify import (
    Category,
    Confidence,
    classify_log,
    combine,
    detect_flakiness,
    extract_failing_tests,
)
from ci_doctor.models import WorkflowRun
from tests.factories import make_run

PYTEST_LOG = (Path(__file__).parent / "fixtures" / "pytest_failure.log").read_text("utf-8")


# ---------------------------------------------------------------- classify_log


@pytest.mark.parametrize(
    ("log", "category"),
    [
        (
            "ImportError while importing test module\n"
            "E   ModuleNotFoundError: No module named 'requests'",
            Category.MISSING_DEPENDENCY,
        ),
        ("Error: Cannot find module 'express'", Category.MISSING_DEPENDENCY),
        (
            "ERROR: Could not find a version that satisfies the requirement foo==9\n"
            "ERROR: No matching distribution found for foo==9",
            Category.MISSING_DEPENDENCY,
        ),
        ("npm ERR! code ERESOLVE", Category.MISSING_DEPENDENCY),
        ("FAILED tests/test_a.py::test_b - assert 1 == 2\n1 failed", Category.TEST_FAILURE),
        ("Tests:       2 failed, 40 passed, 42 total", Category.TEST_FAILURE),
        ("--- FAIL: TestParse (0.00s)", Category.TEST_FAILURE),
        ("[ERROR] Tests run: 12, Failures: 1, Errors: 0", Category.TEST_FAILURE),
        (
            '  File "app.py", line 3\n    def f(\nSyntaxError: invalid syntax',
            Category.COMPILATION_ERROR,
        ),
        ("src/index.ts(4,7): error TS2322: Type 'string'", Category.COMPILATION_ERROR),
        ("error[E0425]: cannot find value `x` in this scope", Category.COMPILATION_ERROR),
        ("main.go:12:5: error: undefined: foo", Category.COMPILATION_ERROR),
        ("Would reformat: src/app.py\n1 file would be reformatted", Category.LINT_OR_FORMAT),
        ("✖ 3 problems (3 errors, 0 warnings)", Category.LINT_OR_FORMAT),
        (
            "##[error]The job running on runner X has exceeded the maximum execution time"
            " of 10 minutes.",
            Category.TIMEOUT,
        ),
        ("Error: Timeout of 2000ms exceeded.", Category.TIMEOUT),
        ("OSError: [Errno 28] No space left on device", Category.INFRASTRUCTURE),
        ("fatal: unable to access: Could not resolve host: github.com", Category.INFRASTRUCTURE),
    ],
)
def test_categories(log: str, category: Category):
    assert classify_log(log).category is category


def test_real_pytest_log_is_a_test_failure_with_high_confidence():
    result = classify_log(PYTEST_LOG)

    assert result.category is Category.TEST_FAILURE
    assert result.confidence is Confidence.HIGH
    assert result.failing_tests == ["tests/test_auth.py::test_login_rejects_bad_password"]
    assert any(line.startswith("FAILED tests/test_auth.py") for line in result.evidence)


def test_missing_module_beats_the_test_errors_it_causes():
    log = "E   ModuleNotFoundError: No module named 'requests'\nERROR tests/test_api.py\n1 failed"

    result = classify_log(log)

    assert result.category is Category.MISSING_DEPENDENCY
    assert result.scores == {"missing_dependency": 3, "test_failure": 1}


def test_unknown_when_nothing_matches():
    result = classify_log("Process completed with exit code 1.")

    assert result.category is Category.UNKNOWN
    assert result.confidence is Confidence.LOW
    assert result.evidence == []


@pytest.mark.parametrize(
    ("log", "confidence"),
    [
        ("FAILED t.py::a\n--- FAIL: TestX", Confidence.HIGH),  # 6 vs 0
        ("FAILED t.py::a\nNo space left on device", Confidence.MEDIUM),  # 3 vs 4 -> infra 4
        ("Error: Timeout of 50ms exceeded", Confidence.MEDIUM),  # 2
        ("2 failed", Confidence.LOW),  # 1
    ],
)
def test_confidence_levels(log: str, confidence: Confidence):
    assert classify_log(log).confidence is confidence


def test_extract_failing_tests_from_several_runners():
    log = (
        "FAILED tests/test_a.py::test_one - assert False\n"
        "FAILED tests/test_a.py::test_one - assert False\n"
        "--- FAIL: TestParse (0.01s)\n"
        "    \u2715 renders the header (12 ms)\n"
        "    \u00d7 handles empty input\n"
    )

    assert extract_failing_tests(log) == [
        "tests/test_a.py::test_one",
        "TestParse",
        "renders the header",
        "handles empty input",
    ]


# ---------------------------------------------------------------- flakiness


def run(run_id: int, conclusion: str, sha: str = "aaa", day: int = 1) -> WorkflowRun:
    return WorkflowRun.from_api(
        make_run(
            run_id, conclusion=conclusion, head_sha=sha, created_at=f"2026-12-{day:02d}T10:00:00Z"
        )
    )


def test_same_commit_success_is_a_strong_flaky_signal():
    current = run(10, "failure", sha="abc1234")
    history = [current, run(9, "success", sha="abc1234"), run(8, "success", sha="old")]

    signal = detect_flakiness(current, history)

    assert signal is not None and signal.strong
    assert signal.related_runs == [9]
    assert "abc1234" in signal.reason


def test_flipping_branch_is_a_weak_signal():
    outcomes = ["success", "failure", "success", "failure", "success"]
    history = [run(i, c, sha=f"s{i}", day=i) for i, c in enumerate(outcomes, start=1)]
    current = run(99, "failure", sha="new", day=20)

    signal = detect_flakiness(current, [current, *history])

    assert signal is not None and not signal.strong
    assert "4 times" in signal.reason


def test_stable_history_is_not_flaky():
    history = [run(i, "success", sha=f"s{i}", day=i) for i in range(1, 6)]
    current = run(99, "failure", sha="new", day=20)

    assert detect_flakiness(current, history) is None


def test_cancelled_runs_are_ignored():
    current = run(10, "failure", sha="abc")
    history = [run(9, "cancelled", sha="abc")]

    assert detect_flakiness(current, history) is None


# ---------------------------------------------------------------- combine


def test_test_failure_with_strong_signal_becomes_flaky():
    current = run(10, "failure", sha="abc")
    signal = detect_flakiness(current, [run(9, "success", sha="abc")])

    result = combine(current, classify_log(PYTEST_LOG), signal)

    assert result.category is Category.FLAKY_TEST_SUSPECTED
    assert result.confidence is Confidence.MEDIUM
    assert result.run_id == 10
    assert result.failing_tests  # log details are kept


def test_compilation_error_is_never_called_flaky_but_confidence_drops():
    current = run(10, "failure", sha="abc")
    signal = detect_flakiness(current, [run(9, "success", sha="abc")])
    log = classify_log("error TS2322: Type 'string' is not assignable\nerror TS2304: x")

    result = combine(current, log, signal)

    assert result.category is Category.COMPILATION_ERROR
    assert result.confidence is Confidence.MEDIUM


def test_no_signal_keeps_the_log_verdict():
    current = run(10, "failure")

    result = combine(current, classify_log(PYTEST_LOG), None)

    assert result.category is Category.TEST_FAILURE
    assert result.confidence is Confidence.HIGH
    assert result.flakiness is None
