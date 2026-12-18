"""CI-Doctor MCP server: exposes CI diagnosis tools to an AI agent.

Tool docstrings are sent to the agent as tool descriptions: they say when to use
each tool and what it returns.
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from typing import Annotated, ParamSpec, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ci_doctor.classify import FailureClassification
from ci_doctor.config import load_settings
from ci_doctor.errors import CIDoctorError
from ci_doctor.github_client import GitHubClient
from ci_doctor.models import FailureSummary, Job, LogExcerpt, WorkflowRun
from ci_doctor.prompts import DIAGNOSIS_GUIDE, diagnosis_prompt
from ci_doctor.service import CIDoctor

P = ParamSpec("P")
R = TypeVar("R")

INSTRUCTIONS = """\
CI-Doctor reads GitHub Actions results to explain why a CI pipeline failed.
Typical flow: list_failed_runs -> summarize_failure(run_id) -> classify_failure(run_id).
Use get_failed_jobs and get_job_logs to dig deeper (e.g. a larger max_lines). Logs are
already truncated around errors and secrets are masked. Base every conclusion on the
log excerpt. The resource ci-doctor://guide/diagnosis describes the expected answer."""

# GitHub owner/repo names: letters, digits, '-', '_' and '.'. The pattern also
# blocks path injection such as '../' in the URL we build.
Owner = Annotated[
    str,
    Field(pattern=r"^[A-Za-z0-9_.-]{1,100}$", description="Repository owner (user or org)."),
]
Repo = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,100}$", description="Repository name.")]
RunId = Annotated[int, Field(gt=0, description="Workflow run id (from list_failed_runs).")]
JobId = Annotated[int, Field(gt=0, description="Job id (from get_failed_jobs).")]

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=True)


def _report_errors(fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    """Turn domain errors into ToolError so the agent sees their message."""

    @functools.wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await fn(*args, **kwargs)
        except CIDoctorError as exc:
            raise ToolError(str(exc)) from exc

    return wrapper


def default_client_factory() -> GitHubClient:
    """Build the GitHub client from GITHUB_TOKEN (and optional GITHUB_API_URL)."""
    settings = load_settings()
    return GitHubClient(settings.token, settings.api_url)


def create_server(
    client_factory: Callable[[], GitHubClient] = default_client_factory,
) -> MCPServer:
    """Create the MCP server. The GitHub client is built lazily on the first tool call,
    so a missing token is reported to the agent instead of crashing the server."""
    server = MCPServer("ci-doctor", instructions=INSTRUCTIONS)
    doctor: CIDoctor | None = None

    def get_doctor() -> CIDoctor:
        nonlocal doctor
        if doctor is None:
            doctor = CIDoctor(client_factory())
        return doctor

    @server.tool(annotations=READ_ONLY)
    @_report_errors
    async def list_failed_runs(
        owner: Owner,
        repo: Repo,
        limit: Annotated[int, Field(ge=1, le=100, description="How many runs.")] = 10,
    ) -> list[WorkflowRun]:
        """List the most recent failed GitHub Actions runs of a repository, newest first.

        Returns for each run: id, workflow name, branch, commit sha and message, date
        and URL. Use a run id with summarize_failure to find out why it failed.
        """
        return await get_doctor().list_failed_runs(owner, repo, limit)

    @server.tool(annotations=READ_ONLY)
    @_report_errors
    async def get_failed_jobs(owner: Owner, repo: Repo, run_id: RunId) -> list[Job]:
        """List the jobs that failed or timed out in a workflow run.

        Each job includes `failed_step`: the first step that failed (number and name).
        Use a job id with get_job_logs to read its log.
        """
        return await get_doctor().get_failed_jobs(owner, repo, run_id)

    @server.tool(annotations=READ_ONLY)
    @_report_errors
    async def get_job_logs(
        owner: Owner,
        repo: Repo,
        job_id: JobId,
        max_lines: Annotated[
            int, Field(ge=20, le=2000, description="Maximum number of log lines returned.")
        ] = 300,
    ) -> LogExcerpt:
        """Read the log of a job, smartly truncated around the errors.

        Keeps the lines before and after error markers (##[error], FAILED,
        AssertionError, exceptions, 'exit code', tracebacks...) and the end of the log;
        skipped parts are shown as '... [N lines omitted] ...'. Timestamps and colours
        are removed and secrets are masked as [REDACTED].
        """
        return await get_doctor().get_job_logs(owner, repo, job_id, max_lines)

    @server.tool(annotations=READ_ONLY)
    @_report_errors
    async def summarize_failure(owner: Owner, repo: Repo, run_id: RunId) -> FailureSummary:
        """Collect everything needed to diagnose a failed run in one call.

        Returns the run (workflow, branch, commit), and for each failed job (up to 3):
        the failed step and a log excerpt around the error. Start here to explain
        why a build failed.
        """
        return await get_doctor().summarize_failure(owner, repo, run_id)

    @server.tool(annotations=READ_ONLY)
    @_report_errors
    async def classify_failure(owner: Owner, repo: Repo, run_id: RunId) -> FailureClassification:
        """Give a first, rule-based category for a failed run, with evidence.

        Categories: test_failure, flaky_test_suspected, compilation_error,
        missing_dependency, lint_or_format, timeout, infrastructure, unknown.
        Also checks recent runs of the same workflow and branch: if the same commit
        passed elsewhere, the failure is flagged as a suspected flaky test. Treat the
        result as a hint to confirm with the log, not as the final diagnosis.
        """
        return await get_doctor().classify_failure(owner, repo, run_id)

    @server.prompt(title="Diagnose a CI failure")
    def diagnose_ci_failure(owner: str, repo: str, run_id: str = "") -> str:
        """Guided diagnosis: probable cause, file and line, fix, confidence level."""
        return diagnosis_prompt(owner, repo, run_id)

    @server.resource(
        "ci-doctor://guide/diagnosis",
        name="diagnosis-guide",
        title="CI diagnosis guide",
        mime_type="text/markdown",
    )
    def diagnosis_guide() -> str:
        """Method and answer format for a CI failure diagnosis."""
        return DIAGNOSIS_GUIDE

    return server


def main() -> None:
    """Entry point: serve CI-Doctor over stdio."""
    create_server().run()


if __name__ == "__main__":
    main()
