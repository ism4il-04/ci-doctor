"""Use cases behind the MCP tools: combine GitHub calls with log processing."""

from __future__ import annotations

import asyncio

from ci_doctor.classify import FailureClassification, classify_log, combine, detect_flakiness
from ci_doctor.errors import CIDoctorError
from ci_doctor.github_client import GitHubClient
from ci_doctor.logs import truncate_log
from ci_doctor.models import FailureSummary, Job, JobFailure, LogExcerpt, WorkflowRun
from ci_doctor.redact import redact_secrets

SUMMARY_MAX_JOBS = 3
SUMMARY_MAX_LINES = 150
HISTORY_SIZE = 20


class CIDoctor:
    """Diagnosis use cases, independent from the MCP transport."""

    def __init__(self, github: GitHubClient) -> None:
        self.github = github

    async def list_failed_runs(self, owner: str, repo: str, limit: int = 10) -> list[WorkflowRun]:
        """Most recent failed workflow runs, newest first."""
        return await self.github.list_runs(owner, repo, limit=limit, status="failure")

    async def get_failed_jobs(self, owner: str, repo: str, run_id: int) -> list[Job]:
        """Jobs of a run that failed or timed out."""
        jobs = await self.github.list_jobs(owner, repo, run_id)
        return [job for job in jobs if job.failed]

    async def get_job_logs(
        self, owner: str, repo: str, job_id: int, max_lines: int = 300
    ) -> LogExcerpt:
        """Job log with secrets masked, truncated around the errors."""
        raw = await self.github.get_job_logs(owner, repo, job_id)
        redacted = redact_secrets(raw)  # before truncation: nothing escapes
        excerpt = truncate_log(redacted.text, max_lines)
        return LogExcerpt(
            job_id=job_id,
            total_lines=excerpt.total_lines,
            kept_lines=excerpt.kept_lines,
            truncated=excerpt.truncated,
            matched_keywords=excerpt.matched_keywords,
            error_lines=excerpt.error_lines,
            secrets_redacted=redacted.count,
            text=excerpt.text,
        )

    async def summarize_failure(self, owner: str, repo: str, run_id: int) -> FailureSummary:
        """Run metadata, failed jobs and their log excerpts, fetched concurrently."""
        run, jobs = await asyncio.gather(
            self.github.get_run(owner, repo, run_id),
            self.github.list_jobs(owner, repo, run_id),
        )
        failed = [job for job in jobs if job.failed]
        failures = await asyncio.gather(
            *(self._job_failure(owner, repo, job) for job in failed[:SUMMARY_MAX_JOBS])
        )
        return FailureSummary(
            run=run,
            total_jobs=len(jobs),
            failed_jobs=list(failures),
            note=_summary_note(run, failed),
        )

    async def classify_failure(self, owner: str, repo: str, run_id: int) -> FailureClassification:
        """Rule-based category of the failure, checked against recent runs for flakiness."""
        summary = await self.summarize_failure(owner, repo, run_id)
        run = summary.run
        history = await self.github.list_runs(
            owner, repo, limit=HISTORY_SIZE, branch=run.branch, workflow_id=run.workflow_id
        )
        logs = "\n".join(f.log.text for f in summary.failed_jobs if f.log)
        return combine(run, classify_log(logs), detect_flakiness(run, history))

    async def _job_failure(self, owner: str, repo: str, job: Job) -> JobFailure:
        # One unreadable log (expired, forbidden) must not hide the other jobs.
        try:
            log = await self.get_job_logs(owner, repo, job.id, SUMMARY_MAX_LINES)
        except CIDoctorError as exc:
            return JobFailure(job=job, log_error=str(exc))
        return JobFailure(job=job, log=log)


def _summary_note(run: WorkflowRun, failed: list[Job]) -> str | None:
    if not failed:
        return (
            f"No failed job in run {run.id} (conclusion: {run.conclusion}). "
            "The run may still be in progress, cancelled, or failed before any job started."
        )
    if len(failed) > SUMMARY_MAX_JOBS:
        skipped = ", ".join(str(job.id) for job in failed[SUMMARY_MAX_JOBS:])
        return (
            f"Only the first {SUMMARY_MAX_JOBS} failed jobs have logs here; also failed: {skipped}."
        )
    return None
