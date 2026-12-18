"""Rule-based first classification of a CI failure.

This is a cheap, explainable pre-diagnosis: each rule is a regex with a weight,
the category with the highest score wins, and the matching lines are returned as
evidence. The agent confirms or corrects it by reading the log.
"""

from __future__ import annotations

import itertools
import re
from collections import defaultdict
from collections.abc import Iterable
from enum import StrEnum

from pydantic import BaseModel, Field

from ci_doctor.logs import clean_log
from ci_doctor.models import WorkflowRun


class Category(StrEnum):
    TEST_FAILURE = "test_failure"
    FLAKY_TEST_SUSPECTED = "flaky_test_suspected"
    COMPILATION_ERROR = "compilation_error"
    MISSING_DEPENDENCY = "missing_dependency"
    LINT_OR_FORMAT = "lint_or_format"
    TIMEOUT = "timeout"
    INFRASTRUCTURE = "infrastructure"
    UNKNOWN = "unknown"


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


_RULES: tuple[tuple[Category, int, re.Pattern[str]], ...] = tuple(
    (category, weight, re.compile(pattern, re.MULTILINE))
    for category, weight, pattern in [
        # --- missing dependency
        (Category.MISSING_DEPENDENCY, 3, r"ModuleNotFoundError: No module named"),
        (Category.MISSING_DEPENDENCY, 3, r"Cannot find module '|Module not found: Error"),
        (
            Category.MISSING_DEPENDENCY,
            3,
            r"No matching distribution found|Could not find a version",
        ),
        (Category.MISSING_DEPENDENCY, 3, r"npm ERR! (?:code )?(?:E404|ERESOLVE)"),
        (Category.MISSING_DEPENDENCY, 3, r"Could not resolve dependencies|Could not find artifact"),
        (Category.MISSING_DEPENDENCY, 3, r"cannot find package|no required module provides"),
        (Category.MISSING_DEPENDENCY, 2, r"command not found|: not found$"),
        # --- test failure
        (Category.TEST_FAILURE, 3, r"^FAILED \S+::\S+"),  # pytest
        (Category.TEST_FAILURE, 3, r"^Tests:\s+\d+ failed"),  # jest
        (Category.TEST_FAILURE, 3, r"^--- FAIL: \w+"),  # go test
        (Category.TEST_FAILURE, 3, r"Tests run:.*Failures: [1-9]|There are test failures"),  # maven
        (Category.TEST_FAILURE, 2, r"\bAssertionError\b|\bexpect\(.*\)\.to"),
        (Category.TEST_FAILURE, 1, r"\b\d+ failed\b"),
        # --- compilation
        (Category.COMPILATION_ERROR, 3, r"\bSyntaxError\b|\bIndentationError\b"),
        (Category.COMPILATION_ERROR, 3, r"error TS\d+:|error\[E\d+\]"),  # TypeScript, Rust
        (Category.COMPILATION_ERROR, 3, r"\.java:\[?\d+.*\berror\b|COMPILATION ERROR"),
        (Category.COMPILATION_ERROR, 3, r"\.(?:c|cc|cpp|h|go|kt|swift):\d+:\d+: error"),
        (Category.COMPILATION_ERROR, 2, r"undefined reference to|cannot find symbol"),
        # --- lint / format
        (Category.LINT_OR_FORMAT, 3, r"would reformat|Would reformat"),
        (Category.LINT_OR_FORMAT, 3, r"\d+ problems? \(\d+ errors?"),  # eslint
        (Category.LINT_OR_FORMAT, 2, r"^Found \d+ errors?\b"),  # ruff, mypy
        (Category.LINT_OR_FORMAT, 2, r"\b(?:ruff|flake8|pylint|eslint|prettier) .*(?:fail|error)"),
        # --- timeout
        (Category.TIMEOUT, 4, r"has exceeded the maximum execution time"),
        (Category.TIMEOUT, 2, r"\btimed out\b|Timeout of \d+ms exceeded|\bTimeoutError\b"),
        # --- infrastructure
        (Category.INFRASTRUCTURE, 4, r"No space left on device"),
        (Category.INFRASTRUCTURE, 4, r"lost communication with the server|received a shutdown"),
        (Category.INFRASTRUCTURE, 2, r"ECONNRESET|ETIMEDOUT|Could not resolve host"),
        (Category.INFRASTRUCTURE, 2, r"\b(?:502 Bad Gateway|503 Service Unavailable)\b"),
    ]
)

_FAILING_TEST_PATTERNS = (
    re.compile(r"^FAILED (\S+::\S+)", re.MULTILINE),  # pytest
    re.compile(r"^--- FAIL: (\S+)", re.MULTILINE),  # go
    re.compile("^\\s*[\u2715\u00d7] (.+?)(?: \\(\\d+ ?ms\\))?$", re.MULTILINE),  # jest: ✕
)
MAX_EVIDENCE = 5


class LogClassification(BaseModel):
    """What the log alone says about the failure."""

    category: Category
    confidence: Confidence
    scores: dict[str, int] = Field(description="Score of each category with a match.")
    evidence: list[str] = Field(description="Log lines that triggered the winning rules.")
    failing_tests: list[str]


class FlakinessSignal(BaseModel):
    """Evidence that the failure may not be caused by the code."""

    strong: bool = Field(description="True if the same commit both passed and failed.")
    reason: str
    related_runs: list[int]


class FailureClassification(LogClassification):
    """Final classification of a run, combining its log and its recent history."""

    run_id: int
    flakiness: FlakinessSignal | None = None


def classify_log(text: str) -> LogClassification:
    """Classify a failure from its log text (raw or cleaned) with weighted regex rules."""
    text = "\n".join(clean_log(text))  # timestamps would break the ^-anchored rules
    scores: dict[Category, int] = defaultdict(int)
    evidence: dict[Category, list[str]] = defaultdict(list)
    for category, weight, pattern in _RULES:
        match = pattern.search(text)
        if match:
            scores[category] += weight
            evidence[category].append(_line_of(text, match.start()))

    if not scores:
        best, confidence = Category.UNKNOWN, Confidence.LOW
    else:
        best = max(scores, key=lambda c: scores[c])  # ties: first rule group wins
        confidence = _confidence(scores[best], scores.values())
    return LogClassification(
        category=best,
        confidence=confidence,
        scores={c.value: s for c, s in scores.items()},
        evidence=list(dict.fromkeys(evidence[best]))[:MAX_EVIDENCE],
        failing_tests=extract_failing_tests(text),
    )


def extract_failing_tests(text: str) -> list[str]:
    """Names of failing tests reported by pytest, go test or jest."""
    names = [m.group(1).strip() for p in _FAILING_TEST_PATTERNS for m in p.finditer(text)]
    return list(dict.fromkeys(names))


def detect_flakiness(run: WorkflowRun, history: list[WorkflowRun]) -> FlakinessSignal | None:
    """Look for a flaky pattern in recent runs of the same workflow and branch.

    Strong signal: another run on the *same commit* succeeded (same code, other
    result). Weak signal: the branch keeps flipping between success and failure.
    """
    others = [r for r in history if r.id != run.id and r.conclusion in {"success", "failure"}]
    same_commit_ok = [r.id for r in others if r.commit_sha == run.commit_sha and _ok(r)]
    if same_commit_ok:
        return FlakinessSignal(
            strong=True,
            reason=f"Commit {run.commit_sha[:7]} also has successful run(s) of this workflow.",
            related_runs=same_commit_ok,
        )
    outcomes = [_ok(r) for r in sorted(others, key=lambda r: r.created_at)]
    flips = sum(1 for a, b in itertools.pairwise(outcomes) if a != b)
    if flips >= 3:
        return FlakinessSignal(
            strong=False,
            reason=f"This workflow flipped between success and failure {flips} times recently.",
            related_runs=[r.id for r in others],
        )
    return None


def combine(
    run: WorkflowRun, log: LogClassification, flakiness: FlakinessSignal | None
) -> FailureClassification:
    """Merge log classification and flakiness into the final verdict."""
    category, confidence = log.category, log.confidence
    if flakiness and flakiness.strong and category in _FLAKY_PRONE:
        category = Category.FLAKY_TEST_SUSPECTED
        confidence = Confidence.MEDIUM
    elif flakiness and confidence is Confidence.HIGH:
        confidence = Confidence.MEDIUM  # history casts doubt on the log's verdict
    return FailureClassification(
        **log.model_dump(exclude={"category", "confidence"}),
        category=category,
        confidence=confidence,
        run_id=run.id,
        flakiness=flakiness,
    )


_FLAKY_PRONE = {Category.TEST_FAILURE, Category.TIMEOUT, Category.INFRASTRUCTURE, Category.UNKNOWN}


def _ok(run: WorkflowRun) -> bool:
    return run.conclusion == "success"


def _confidence(best: int, all_scores: Iterable[int]) -> Confidence:
    scores = sorted(all_scores, reverse=True)
    runner_up = scores[1] if len(scores) > 1 else 0
    if best >= 3 and best >= 2 * runner_up:
        return Confidence.HIGH
    if best >= 2:
        return Confidence.MEDIUM
    return Confidence.LOW


def _line_of(text: str, index: int) -> str:
    start = text.rfind("\n", 0, index) + 1
    end = text.find("\n", index)
    return text[start : end if end != -1 else len(text)].strip()
