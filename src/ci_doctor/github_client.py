"""Thin async client for the GitHub Actions REST API.

It only knows how to call GitHub and translate HTTP failures into domain errors
(see ci_doctor.errors). Log processing and diagnosis live elsewhere.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Self

import httpx

from ci_doctor import __version__
from ci_doctor.config import DEFAULT_API_URL
from ci_doctor.errors import (
    AuthenticationError,
    GitHubAPIError,
    LogsExpiredError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
)
from ci_doctor.models import Job, WorkflowRun

API_VERSION = "2022-11-28"
MAX_PER_PAGE = 100


class GitHubClient:
    """Read-only access to the GitHub Actions endpoints CI-Doctor needs."""

    def __init__(
        self,
        token: str,
        api_url: str = DEFAULT_API_URL,
        *,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=api_url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION,
                "User-Agent": f"ci-doctor/{__version__}",
            },
            timeout=timeout,
            # Logs are served through a redirect to blob storage. httpx drops the
            # Authorization header when the redirect leaves api.github.com.
            follow_redirects=True,
            transport=transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying HTTP connection pool."""
        await self._http.aclose()

    # ------------------------------------------------------------------ endpoints

    async def list_runs(
        self,
        owner: str,
        repo: str,
        *,
        limit: int = 10,
        status: str | None = None,
        branch: str | None = None,
        workflow_id: int | None = None,
    ) -> list[WorkflowRun]:
        """List the most recent workflow runs, newest first."""
        path = (
            f"/repos/{owner}/{repo}/actions/workflows/{workflow_id}/runs"
            if workflow_id
            else f"/repos/{owner}/{repo}/actions/runs"
        )
        params: dict[str, str | int] = {"per_page": _clamp(limit)}
        if status:
            params["status"] = status
        if branch:
            params["branch"] = branch
        data = await self._get_json(path, params, what=f"repository {owner}/{repo}")
        return [WorkflowRun.from_api(r) for r in data.get("workflow_runs", [])][:limit]

    async def get_run(self, owner: str, repo: str, run_id: int) -> WorkflowRun:
        """Fetch one workflow run."""
        data = await self._get_json(
            f"/repos/{owner}/{repo}/actions/runs/{run_id}",
            what=f"run {run_id} in {owner}/{repo}",
        )
        return WorkflowRun.from_api(data)

    async def list_jobs(self, owner: str, repo: str, run_id: int) -> list[Job]:
        """List the jobs of the latest attempt of a workflow run."""
        data = await self._get_json(
            f"/repos/{owner}/{repo}/actions/runs/{run_id}/jobs",
            {"filter": "latest", "per_page": MAX_PER_PAGE},
            what=f"run {run_id} in {owner}/{repo}",
        )
        return [Job.from_api(j) for j in data.get("jobs", [])]

    async def get_job_logs(self, owner: str, repo: str, job_id: int) -> str:
        """Download the raw plain-text log of a job."""
        response = await self._request(
            f"/repos/{owner}/{repo}/actions/jobs/{job_id}/logs",
            what=f"logs of job {job_id} in {owner}/{repo}",
        )
        return response.text

    # ------------------------------------------------------------------ plumbing

    async def _get_json(
        self, path: str, params: dict[str, Any] | None = None, *, what: str
    ) -> dict[str, Any]:
        response = await self._request(path, params, what=what)
        try:
            data = response.json()
        except ValueError as exc:
            raise GitHubAPIError(f"GitHub returned invalid JSON for {what}.") from exc
        if not isinstance(data, dict):
            raise GitHubAPIError(f"Unexpected GitHub payload for {what}.")
        return data

    async def _request(
        self, path: str, params: dict[str, Any] | None = None, *, what: str
    ) -> httpx.Response:
        try:
            response = await self._http.get(path, params=params)
        except httpx.TimeoutException as exc:
            raise GitHubAPIError(f"Timed out while fetching {what} from GitHub.") from exc
        except httpx.HTTPError as exc:
            raise GitHubAPIError(f"Network error while fetching {what}: {exc}") from exc
        _raise_for_status(response, what)
        return response


def _raise_for_status(response: httpx.Response, what: str) -> None:
    """Translate a GitHub HTTP error into a CI-Doctor domain error."""
    code = response.status_code
    if code < 400:
        return
    if _is_rate_limited(response):
        raise RateLimitError(_rate_limit_reset(response))
    if code == 401:
        raise AuthenticationError(
            "GitHub rejected the token (401). Check that GITHUB_TOKEN is valid and not expired."
        )
    if code == 403:
        raise PermissionDeniedError(
            f"Access to {what} is forbidden (403). The token needs read access to "
            "'Actions' and 'Contents' on this repository."
        )
    if code == 404:
        raise NotFoundError(
            f"{what[0].upper()}{what[1:]} was not found (404). Check the owner, repository "
            "and id; for a private repository, make sure the token can access it."
        )
    if code == 410:
        raise LogsExpiredError(
            f"The {what} have expired (410): GitHub deletes logs after the retention period."
        )
    raise GitHubAPIError(f"GitHub API error {code} while fetching {what}.")


def _is_rate_limited(response: httpx.Response) -> bool:
    if response.status_code == 429:
        return True
    if response.status_code != 403:
        return False
    if response.headers.get("x-ratelimit-remaining") == "0":
        return True
    # Secondary rate limits come with Retry-After or a telling message.
    return "retry-after" in response.headers or "rate limit" in response.text.lower()


def _rate_limit_reset(response: httpx.Response) -> datetime | None:
    reset = response.headers.get("x-ratelimit-reset")
    if reset and reset.isdigit():
        return datetime.fromtimestamp(int(reset), tz=UTC)
    retry_after = response.headers.get("retry-after")
    if retry_after and retry_after.isdigit():
        return datetime.fromtimestamp(datetime.now(UTC).timestamp() + int(retry_after), tz=UTC)
    return None


def _clamp(limit: int) -> int:
    return max(1, min(limit, MAX_PER_PAGE))
