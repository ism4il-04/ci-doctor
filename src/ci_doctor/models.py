"""Typed data returned by CI-Doctor tools.

These pydantic models do two jobs: they turn GitHub's large JSON payloads into a
small, stable shape, and they give MCP clients a JSON schema of each tool's output.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

FAILED_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure"})


class WorkflowRun(BaseModel):
    """A GitHub Actions workflow run."""

    id: int
    workflow_name: str
    workflow_id: int
    run_number: int
    run_attempt: int = 1
    event: str
    status: str | None
    conclusion: str | None
    branch: str | None
    commit_sha: str
    commit_message: str | None = Field(None, description="First line of the head commit message.")
    created_at: datetime
    html_url: str

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> WorkflowRun:
        """Build a WorkflowRun from a /actions/runs item."""
        message = (data.get("head_commit") or {}).get("message") or ""
        return cls(
            id=data["id"],
            workflow_name=data.get("name") or data.get("display_title") or "unknown",
            workflow_id=data["workflow_id"],
            run_number=data["run_number"],
            run_attempt=data.get("run_attempt") or 1,
            event=data.get("event") or "unknown",
            status=data.get("status"),
            conclusion=data.get("conclusion"),
            branch=data.get("head_branch"),
            commit_sha=data["head_sha"],
            commit_message=message.splitlines()[0] if message else None,
            created_at=data["created_at"],
            html_url=data["html_url"],
        )


class FailedStep(BaseModel):
    """The step of a job where the failure happened."""

    number: int
    name: str
    conclusion: str


class Job(BaseModel):
    """A job of a workflow run."""

    id: int
    run_id: int
    name: str
    status: str | None
    conclusion: str | None
    started_at: datetime | None
    completed_at: datetime | None
    html_url: str | None
    runner_name: str | None = None
    failed_step: FailedStep | None = Field(
        None, description="First step whose conclusion is a failure, if any."
    )

    @property
    def failed(self) -> bool:
        return self.conclusion in FAILED_CONCLUSIONS

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Job:
        """Build a Job from a /actions/runs/{id}/jobs item."""
        failed_step = next(
            (
                FailedStep(number=s["number"], name=s["name"], conclusion=s["conclusion"])
                for s in data.get("steps") or []
                if s.get("conclusion") in FAILED_CONCLUSIONS
            ),
            None,
        )
        return cls(
            id=data["id"],
            run_id=data["run_id"],
            name=data["name"],
            status=data.get("status"),
            conclusion=data.get("conclusion"),
            started_at=data.get("started_at"),
            completed_at=data.get("completed_at"),
            html_url=data.get("html_url"),
            runner_name=data.get("runner_name"),
            failed_step=failed_step,
        )


class LogExcerpt(BaseModel):
    """The useful part of a job log, with secrets masked."""

    job_id: int
    total_lines: int = Field(description="Number of lines in the full log.")
    kept_lines: int = Field(description="Number of log lines kept in `text`.")
    truncated: bool
    matched_keywords: list[str] = Field(description="Kinds of error markers found in the log.")
    error_lines: list[int] = Field(description="1-based line numbers of error markers.")
    secrets_redacted: int = Field(description="How many secrets were masked.")
    text: str


class JobFailure(BaseModel):
    """A failed job and the relevant excerpt of its log."""

    job: Job
    log: LogExcerpt | None = None
    log_error: str | None = Field(None, description="Why the log could not be fetched, if so.")


class FailureSummary(BaseModel):
    """Everything an agent needs to diagnose a failed run."""

    run: WorkflowRun
    total_jobs: int
    failed_jobs: list[JobFailure]
    note: str | None = None
