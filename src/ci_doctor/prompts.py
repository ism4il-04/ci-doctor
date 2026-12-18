"""Guidance given to the agent: how to run a CI diagnosis and how to report it."""

from __future__ import annotations

DIAGNOSIS_GUIDE = """\
# CI diagnosis guide

## Method
1. If no run id is given, call `list_failed_runs` and pick the most recent failure
   (or the one on the branch the user cares about).
2. Call `summarize_failure` for that run. Read the failed step and the log excerpt.
3. Call `classify_failure` for a first, rule-based category and a flakiness check.
4. If the excerpt is not enough, call `get_job_logs` with a larger `max_lines`.
5. If you have access to the repository code, open the file and line from the log.

## Rules
- Base every claim on a quoted log line. Never invent a file, line or error.
- Distinguish the root cause from its consequences (the first error is often the
  cause; 'exit code 1' is only the consequence).
- A failure on a commit that also passed elsewhere suggests a flaky test, not a bug.
- Secrets are shown as [REDACTED]; never try to recover them.

## Answer format
**Probable cause**: one or two sentences.
**Where**: `path/to/file.ext:line` (or "unknown" if the log does not say).
**Evidence**: the 1 to 5 log lines that prove it, in a code block.
**Suggested fix**: concrete change or command.
**Confidence**: high / medium / low, with one sentence explaining why.
"""


def diagnosis_prompt(owner: str, repo: str, run_id: str = "") -> str:
    """User message that starts a guided diagnosis of a repository's CI."""
    target = f"run {run_id}" if run_id else "the most recent failed run"
    return (
        f"Diagnose why {target} of the GitHub repository {owner}/{repo} failed, "
        f"using the CI-Doctor tools.\n\n{DIAGNOSIS_GUIDE}"
    )
