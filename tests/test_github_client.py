"""Tests of GitHubClient against a mocked GitHub API (respx)."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
import respx

from ci_doctor.errors import (
    AuthenticationError,
    GitHubAPIError,
    LogsExpiredError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
)
from ci_doctor.github_client import GitHubClient
from tests.conftest import TOKEN
from tests.factories import jobs_page, make_job, make_run, make_step, runs_page

RUNS = "/repos/octo/app/actions/runs"


# ---------------------------------------------------------------- happy paths


async def test_list_runs_sends_auth_and_filters(gh_api: respx.MockRouter, client: GitHubClient):
    route = gh_api.get(RUNS).respond(json=runs_page(make_run(1), make_run(2)))

    runs = await client.list_runs("octo", "app", limit=5, status="failure", branch="main")

    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request.headers["X-GitHub-Api-Version"] == "2022-11-28"
    assert dict(request.url.params) == {"per_page": "5", "status": "failure", "branch": "main"}
    assert [r.id for r in runs] == [1, 2]


async def test_list_runs_maps_payload_to_model(gh_api: respx.MockRouter, client: GitHubClient):
    gh_api.get(RUNS).respond(json=runs_page(make_run(7)))

    (run,) = await client.list_runs("octo", "app")

    assert run.workflow_name == "CI"
    assert run.branch == "main"
    assert run.commit_sha == "a1b2c3d4e5f6"
    assert run.commit_message == "Fix login form"  # only the first line
    assert run.created_at == datetime(2026, 12, 1, 10, tzinfo=UTC)


async def test_list_runs_by_workflow_uses_workflow_endpoint(
    gh_api: respx.MockRouter, client: GitHubClient
):
    route = gh_api.get("/repos/octo/app/actions/workflows/42/runs").respond(json=runs_page())

    assert await client.list_runs("octo", "app", workflow_id=42) == []
    assert route.called


@pytest.mark.parametrize(("limit", "expected"), [(0, "1"), (500, "100"), (30, "30")])
async def test_limit_is_clamped_to_github_bounds(
    gh_api: respx.MockRouter, client: GitHubClient, limit: int, expected: str
):
    route = gh_api.get(RUNS).respond(json=runs_page())

    await client.list_runs("octo", "app", limit=limit)

    assert route.calls.last.request.url.params["per_page"] == expected


async def test_list_jobs_detects_failed_step(gh_api: respx.MockRouter, client: GitHubClient):
    gh_api.get(f"{RUNS}/1001/jobs").respond(
        json=jobs_page(make_job(1, name="lint", conclusion="success"), make_job(2))
    )

    lint, test = await client.list_jobs("octo", "app", 1001)

    assert not lint.failed and lint.failed_step is None
    assert test.failed
    assert test.failed_step is not None
    assert (test.failed_step.number, test.failed_step.name) == (3, "Run tests")


async def test_timed_out_step_counts_as_failed(gh_api: respx.MockRouter, client: GitHubClient):
    steps = [make_step(1, "Set up job"), make_step(2, "e2e", "timed_out")]
    gh_api.get(f"{RUNS}/1/jobs").respond(
        json=jobs_page(make_job(9, run_id=1, conclusion="timed_out", steps=steps))
    )

    (job,) = await client.list_jobs("octo", "app", 1)

    assert job.failed
    assert job.failed_step is not None and job.failed_step.name == "e2e"


async def test_get_run(gh_api: respx.MockRouter, client: GitHubClient):
    gh_api.get(f"{RUNS}/55").respond(json=make_run(55, head_commit=None))

    run = await client.get_run("octo", "app", 55)

    assert run.id == 55
    assert run.commit_message is None


async def test_job_logs_follow_redirect_without_leaking_token(
    gh_api: respx.MockRouter, client: GitHubClient
):
    blob = "https://blob.example.net/logs/2001.txt"
    gh_api.get("/repos/octo/app/actions/jobs/2001/logs").respond(302, headers={"Location": blob})
    blob_route = gh_api.get(blob).respond(text="line 1\nline 2\n")

    text = await client.get_job_logs("octo", "app", 2001)

    assert text == "line 1\nline 2\n"
    # Security: the token must not be forwarded to a third-party host.
    assert "Authorization" not in blob_route.calls.last.request.headers


# ---------------------------------------------------------------- error handling


@pytest.mark.parametrize(
    ("status", "error", "message"),
    [
        (401, AuthenticationError, "rejected the token"),
        (403, PermissionDeniedError, "'Actions' and 'Contents'"),
        (404, NotFoundError, "Repository octo/app was not found"),
        (500, GitHubAPIError, "GitHub API error 500"),
    ],
)
async def test_http_errors_become_domain_errors(
    gh_api: respx.MockRouter,
    client: GitHubClient,
    status: int,
    error: type[Exception],
    message: str,
):
    gh_api.get(RUNS).respond(status, json={"message": "nope"})

    with pytest.raises(error, match=message):
        await client.list_runs("octo", "app")


async def test_expired_logs(gh_api: respx.MockRouter, client: GitHubClient):
    gh_api.get("/repos/octo/app/actions/jobs/3/logs").respond(410)

    with pytest.raises(LogsExpiredError, match="retention period"):
        await client.get_job_logs("octo", "app", 3)


async def test_primary_rate_limit_reports_reset_time(
    gh_api: respx.MockRouter, client: GitHubClient
):
    reset = datetime(2026, 12, 1, 14, 32, tzinfo=UTC)
    gh_api.get(RUNS).respond(
        403,
        headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(reset.timestamp()))},
        json={"message": "API rate limit exceeded"},
    )

    with pytest.raises(RateLimitError, match="14:32:00 UTC") as excinfo:
        await client.list_runs("octo", "app")
    assert excinfo.value.reset_at == reset


async def test_secondary_rate_limit_with_retry_after(
    gh_api: respx.MockRouter, client: GitHubClient
):
    gh_api.get(RUNS).respond(403, headers={"retry-after": "60"})

    with pytest.raises(RateLimitError) as excinfo:
        await client.list_runs("octo", "app")
    assert excinfo.value.reset_at is not None


async def test_rate_limit_429_without_headers(gh_api: respx.MockRouter, client: GitHubClient):
    gh_api.get(RUNS).respond(429)

    with pytest.raises(RateLimitError, match="in a few minutes"):
        await client.list_runs("octo", "app")


async def test_network_error(gh_api: respx.MockRouter, client: GitHubClient):
    gh_api.get(RUNS).mock(side_effect=httpx.ConnectError("connection refused"))

    with pytest.raises(GitHubAPIError, match="Network error"):
        await client.list_runs("octo", "app")


async def test_timeout(gh_api: respx.MockRouter, client: GitHubClient):
    gh_api.get(RUNS).mock(side_effect=httpx.ReadTimeout("slow"))

    with pytest.raises(GitHubAPIError, match="Timed out"):
        await client.list_runs("octo", "app")


@pytest.mark.parametrize("body", ["<html>oops</html>", "[1, 2]"])
async def test_unexpected_payload(gh_api: respx.MockRouter, client: GitHubClient, body: str):
    gh_api.get(RUNS).respond(200, text=body)

    with pytest.raises(GitHubAPIError):
        await client.list_runs("octo", "app")
