"""Clean and truncate CI logs around the lines that explain the failure.

A failed job log is often thousands of lines long, but the cause sits in a few
places: the error message, the stack trace before it, and the summary at the end.
`truncate_log` keeps those regions within a line budget and marks what it skipped.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

# GitHub prefixes every line with an ISO-8601 timestamp: noise for the agent.
_TIMESTAMP = re.compile(r"^﻿?\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z ?")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
MAX_LINE_LENGTH = 400

# (label, pattern). The label tells the agent which kind of signal was found.
ERROR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github-error", re.compile(r"##\[error\]")),
    ("exit code", re.compile(r"(?i)\bexit(?:ed with)? code [1-9]\d*")),
    ("traceback", re.compile(r"Traceback \(most recent call last\)")),
    ("FAILED", re.compile(r"\bFAILED\b|\bFAIL\b|--- FAIL:")),
    ("AssertionError", re.compile(r"\bAssertionError\b|\bassert(?:ion)? failed\b", re.I)),
    ("exception", re.compile(r"\b[A-Z]\w*(?:Error|Exception)\b(?!s)")),
    ("error", re.compile(r"(?i)(?<![\w-])error(?:\[\w+\])?:|\bnpm ERR!|\[ERROR\]")),
    ("fatal", re.compile(r"(?i)\bfatal\b|\bpanic:|segmentation fault")),
    ("timeout", re.compile(r"(?i)\btimed out\b|\btimeout\b")),
)


@dataclass(frozen=True)
class TruncatedLog:
    """Result of truncate_log."""

    text: str
    total_lines: int
    kept_lines: int
    truncated: bool
    matched_keywords: list[str] = field(default_factory=list)
    error_lines: list[int] = field(default_factory=list)  # 1-based numbers of matching lines


def clean_log(raw: str) -> list[str]:
    """Split a raw GitHub log into lines without timestamps, ANSI colours or huge lines."""
    lines = []
    for line in raw.splitlines():
        line = _ANSI.sub("", _TIMESTAMP.sub("", line))
        if len(line) > MAX_LINE_LENGTH:
            line = line[:MAX_LINE_LENGTH] + " …[line truncated]"
        lines.append(line)
    return lines


def find_error_lines(lines: list[str]) -> tuple[list[int], list[str]]:
    """Return the indexes of lines matching an error pattern, and the labels found."""
    hits: list[int] = []
    labels: dict[str, None] = {}  # ordered set
    for index, line in enumerate(lines):
        matched = [label for label, pattern in ERROR_PATTERNS if pattern.search(line)]
        if matched:
            hits.append(index)
            labels.update(dict.fromkeys(matched))
    return hits, list(labels)


def truncate_log(
    raw: str,
    max_lines: int = 300,
    *,
    before: int = 15,
    after: int = 8,
    tail: int = 25,
) -> TruncatedLog:
    """Keep at most `max_lines` lines, chosen around errors and at the end of the log.

    Priority: the last `tail` lines (exit code, summaries), then the window around
    the first error (often the root cause), the last error, then the others in order.
    Skipped regions are replaced by a '... [N lines omitted] ...' marker.
    """
    lines = clean_log(raw)
    total = len(lines)
    hits, labels = find_error_lines(lines)
    if total <= max_lines:
        return TruncatedLog("\n".join(lines), total, total, False, labels, [h + 1 for h in hits])

    kept: set[int] = set()
    budget = max(max_lines, 1)
    _add(kept, range(max(total - min(tail, budget // 4), 0), total), budget)
    for hit in _by_priority(hits):
        wide = range(max(hit - before, 0), min(hit + after + 1, total))
        narrow = range(max(hit - 2, 0), min(hit + 3, total))
        if not _add(kept, wide, budget) and not _add(kept, narrow, budget):
            _add(kept, range(hit, hit + 1), budget)
    if not hits:  # nothing recognisable: the end of the log is the best bet
        _add(kept, range(max(total - budget, 0), total), budget)

    text = _render(lines, sorted(kept))
    return TruncatedLog(text, total, len(kept), True, labels, [h + 1 for h in hits])


def _by_priority(hits: list[int]) -> Iterable[int]:
    """First error, last error, then the ones in between (deduplicated)."""
    return list(dict.fromkeys([hits[0], hits[-1], *hits[1:-1]])) if hits else []


def _add(kept: set[int], window: range, budget: int) -> bool:
    """Add the lines of `window` to `kept` if they fit in the budget."""
    new = [i for i in window if i not in kept]
    if len(kept) + len(new) > budget:
        return False
    kept.update(new)
    return True


def _render(lines: list[str], indexes: list[int]) -> str:
    out: list[str] = []
    previous = -1
    for index in indexes:
        gap = index - previous - 1
        if gap > 0:
            out.append(f"... [{gap} lines omitted] ...")
        out.append(lines[index])
        previous = index
    trailing = len(lines) - previous - 1
    if trailing > 0:
        out.append(f"... [{trailing} lines omitted] ...")
    return "\n".join(out)
