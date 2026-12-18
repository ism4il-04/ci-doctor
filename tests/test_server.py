"""End-to-end tests of the MCP tools.

A real MCP client talks to the server in-process; only GitHub is mocked (respx).
This checks what the agent actually receives: schemas, results and error messages.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import respx
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, Tool

from ci_doctor import server as server_module
from ci_doctor.github_client import GitHubClient
from ci_doctor.server import create_server
from tests.factories import jobs_page, make_job, make_run, runs_page

RUNS = "/repos/octo/app/actions/runs"
LOG = (Path(__file__).parent / "fixtures" / "pytest_failure.log").read_text(encoding="utf-8")


class Agent:
    """Plays the AI agent: opens an MCP session to the server for each request.

    Sessions are opened inside the test's own task: an async-generator fixture would
    open and close the anyio task group in different tasks, which anyio forbids.
    """

    def __init__(self, server: MCPServer) -> None:
        self.server = server

    async def list_tools(self) -> list[Tool]:
        async with Client(self.server) as client:
            return (await client.list_tools()).tools

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        async with Client(self.server) as client:
            return await client.call_tool(name, arguments)


@pytest.fixture
def mcp(make_client: Callable[[], GitHubClient]) -> Agent:
    return Agent(create_server(make_client))


async def call(mcp: Agent, tool: str, **arguments: Any) -> CallToolResult:
    return await mcp.call_tool(tool, arguments)


def result_of(response: CallToolResult) -> Any:
    assert not response.is_error, response.content
    assert response.structured_content is not None
    content = response.structured_content
    return content.get("result", content)  # lists are wrapped in {"result": [...]}


def error_text(response: CallToolResult) -> str:
    assert response.is_error
    return response.content[0].text  # type: ignore[union-attr]


# ---------------------------------------------------------------- discovery


async def test_tools_are_listed_with_descriptions_and_read_only_hint(mcp: Agent):
    tools = {tool.name: tool for tool in await mcp.list_tools()}

    assert {
        "list_failed_runs",
        "get_failed_jobs",
        "get_job_logs",
        "summarize_failure",
        "classify_failure",
    } <= tools.keys()
    for tool in tools.values():
        assert tool.description and len(tool.description) > 50
        assert tool.annotations is not None and tool.annotations.read_only_hint
        assert tool.output_schema is not None


# ---------------------------------------------------------------- list_failed_runs


async def test_list_failed_runs(mcp: Agent, gh_api: respx.MockRouter):
    route = gh_api.get(RUNS).respond(json=runs_page(make_run(1), make_run(2, head_branch="dev")))

    runs = result_of(await call(mcp, "list_failed_runs", owner="octo", repo="app", limit=2))

    assert route.calls.last.request.url.params["status"] == "failure"
    assert [(r["id"], r["branch"]) for r in runs] == [(1, "main"), (2, "dev")]
    assert runs[0]["html_url"].endswith("/actions/runs/1")


@pytest.mark.parametrize(
    "arguments",
    [
        {"owner": "../etc", "repo": "app"},
        {"owner": "octo", "repo": "app?x=1"},
        {"owner": "octo", "repo": "app", "limit": 0},
        {"owner": "octo", "repo": "app", "limit": 1000},
    ],
)
async def test_invalid_arguments_never_reach_github(
    mcp: Client, gh_api: respx.MockRouter, arguments: dict[str, Any]
):
    response = await mcp.call_tool("list_failed_runs", arguments)

    assert response.is_error
    assert not gh_api.calls  # validation happened before any HTTP request


# ---------------------------------------------------------------- get_failed_jobs


async def test_get_failed_jobs_returns_only_failures_with_step(
    mcp: Client, gh_api: respx.MockRouter
):
    gh_api.get(f"{RUNS}/1001/jobs").respond(
        json=jobs_page(make_job(1, name="lint", conclusion="success"), make_job(2, name="test"))
    )

    jobs = result_of(await call(mcp, "get_failed_jobs", owner="octo", repo="app", run_id=1001))

    assert [j["name"] for j in jobs] == ["test"]
    assert jobs[0]["failed_step"] == {"number": 3, "name": "Run tests", "conclusion": "failure"}


# ---------------------------------------------------------------- get_job_logs


async def test_get_job_logs_truncates_and_redacts(mcp: Agent, gh_api: respx.MockRouter):
    token = "ghp_" + "x" * 36
    gh_api.get("/repos/octo/app/actions/jobs/2/logs").respond(text=f"Using token {token}\n" + LOG)

    log = result_of(
        await call(mcp, "get_job_logs", owner="octo", repo="app", job_id=2, max_lines=100)
    )

    assert log["truncated"] is True
    assert log["kept_lines"] <= 100 < log["total_lines"]
    # 2 = the token + the test password ("password": "wrong") shown in the log:
    # over-masking is the safe default.
    assert log["secrets_redacted"] == 2
    assert token not in log["text"]
    assert "E       assert 200 == 401" in log["text"]
    assert "AssertionError" in log["matched_keywords"]


async def test_expired_logs_message_reaches_the_agent(mcp: Agent, gh_api: respx.MockRouter):
    gh_api.get("/repos/octo/app/actions/jobs/2/logs").respond(410)

    response = await call(mcp, "get_job_logs", owner="octo", repo="app", job_id=2)

    assert "expired" in error_text(response)


# ---------------------------------------------------------------- summarize_failure


async def test_summarize_failure_collects_run_jobs_and_logs(mcp: Agent, gh_api: respx.MockRouter):
    gh_api.get(f"{RUNS}/1001").respond(json=make_run(1001))
    gh_api.get(f"{RUNS}/1001/jobs").respond(
        json=jobs_page(make_job(1, name="lint", conclusion="success"), make_job(2, name="test"))
    )
    gh_api.get("/repos/octo/app/actions/jobs/2/logs").respond(text=LOG)

    summary = result_of(await call(mcp, "summarize_failure", owner="octo", repo="app", run_id=1001))

    assert summary["run"]["workflow_name"] == "CI"
    assert summary["total_jobs"] == 2
    (failure,) = summary["failed_jobs"]
    assert failure["job"]["failed_step"]["name"] == "Run tests"
    assert "FAILED tests/test_auth.py::test_login_rejects_bad_password" in failure["log"]["text"]
    assert failure["log"]["kept_lines"] <= 150
    assert summary["note"] is None


async def test_summary_survives_one_unreadable_log(mcp: Agent, gh_api: respx.MockRouter):
    gh_api.get(f"{RUNS}/1001").respond(json=make_run(1001))
    gh_api.get(f"{RUNS}/1001/jobs").respond(json=jobs_page(make_job(1), make_job(2)))
    gh_api.get("/repos/octo/app/actions/jobs/1/logs").respond(410)
    gh_api.get("/repos/octo/app/actions/jobs/2/logs").respond(text="Error: boom")

    summary = result_of(await call(mcp, "summarize_failure", owner="octo", repo="app", run_id=1001))

    expired, readable = summary["failed_jobs"]
    assert expired["log"] is None and "expired" in expired["log_error"]
    assert readable["log"]["text"] == "Error: boom"


async def test_summary_caps_the_number_of_logs(mcp: Agent, gh_api: respx.MockRouter):
    gh_api.get(f"{RUNS}/1001").respond(json=make_run(1001))
    gh_api.get(f"{RUNS}/1001/jobs").respond(json=jobs_page(*(make_job(i) for i in range(1, 6))))
    gh_api.get(url__regex=r"/actions/jobs/\d+/logs$").respond(text="Error: boom")

    summary = result_of(await call(mcp, "summarize_failure", owner="octo", repo="app", run_id=1001))

    assert len(summary["failed_jobs"]) == 3
    assert "also failed: 4, 5" in summary["note"]


async def test_summary_of_run_without_failed_job(mcp: Agent, gh_api: respx.MockRouter):
    gh_api.get(f"{RUNS}/1001").respond(json=make_run(1001, conclusion="cancelled"))
    gh_api.get(f"{RUNS}/1001/jobs").respond(json=jobs_page(make_job(1, conclusion="cancelled")))

    summary = result_of(await call(mcp, "summarize_failure", owner="octo", repo="app", run_id=1001))

    assert summary["failed_jobs"] == []
    assert "No failed job" in summary["note"]


# ---------------------------------------------------------------- errors & configuration


@pytest.mark.parametrize(
    ("status", "headers", "message"),
    [
        (404, {}, "was not found"),
        (401, {}, "rejected the token"),
        (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1796200000"}, "rate limit"),
    ],
)
async def test_github_errors_reach_the_agent_as_clear_messages(
    mcp: Client, gh_api: respx.MockRouter, status: int, headers: dict[str, str], message: str
):
    gh_api.get(RUNS).respond(status, headers=headers)

    response = await call(mcp, "list_failed_runs", owner="octo", repo="app")

    assert message in error_text(response)


async def test_missing_token_is_reported_not_crashing(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(server_module, "load_settings", _raise_missing_token)

    response = await call(Agent(create_server()), "list_failed_runs", owner="octo", repo="app")

    assert "GITHUB_TOKEN is not set" in error_text(response)


def _raise_missing_token():
    from ci_doctor.config import load_settings

    return load_settings({})


def test_default_factory_builds_a_client(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_TOKEN", "abc")

    assert isinstance(server_module.default_client_factory(), GitHubClient)


def test_main_runs_the_stdio_server(monkeypatch: pytest.MonkeyPatch):
    calls: list[str] = []
    monkeypatch.setattr("mcp.server.mcpserver.MCPServer.run", lambda self: calls.append(self.name))

    server_module.main()

    assert calls == ["ci-doctor"]


# ---------------------------------------------------------------- classify_failure


def _mock_failed_run(gh_api: respx.MockRouter, log: str, history: list[dict[str, Any]]) -> None:
    gh_api.get(f"{RUNS}/1001").respond(json=make_run(1001, head_sha="abc1234"))
    gh_api.get(f"{RUNS}/1001/jobs").respond(json=jobs_page(make_job(2)))
    gh_api.get("/repos/octo/app/actions/jobs/2/logs").respond(text=log)
    gh_api.get("/repos/octo/app/actions/workflows/42/runs").respond(json=runs_page(*history))


async def test_classify_failure_from_log(mcp: Agent, gh_api: respx.MockRouter):
    _mock_failed_run(gh_api, LOG, history=[make_run(1001, head_sha="abc1234")])

    result = result_of(await call(mcp, "classify_failure", owner="octo", repo="app", run_id=1001))

    assert result["category"] == "test_failure"
    assert result["confidence"] == "high"
    assert result["failing_tests"] == ["tests/test_auth.py::test_login_rejects_bad_password"]
    assert result["flakiness"] is None
    history_request = gh_api.calls.last.request
    assert history_request.url.params["branch"] == "main"


async def test_classify_failure_flags_flaky_test(mcp: Agent, gh_api: respx.MockRouter):
    history = [
        make_run(1001, head_sha="abc1234"),
        make_run(1000, head_sha="abc1234", conclusion="success"),
    ]
    _mock_failed_run(gh_api, LOG, history)

    result = result_of(await call(mcp, "classify_failure", owner="octo", repo="app", run_id=1001))

    assert result["category"] == "flaky_test_suspected"
    assert result["flakiness"]["strong"] is True
    assert result["flakiness"]["related_runs"] == [1000]


# ---------------------------------------------------------------- prompt & resource


async def test_diagnosis_prompt(make_client: Callable[[], GitHubClient]):
    async with Client(create_server(make_client)) as client:
        prompts = (await client.list_prompts()).prompts
        prompt = await client.get_prompt(
            "diagnose_ci_failure", {"owner": "octo", "repo": "app", "run_id": "1001"}
        )

    assert [p.name for p in prompts] == ["diagnose_ci_failure"]
    text = prompt.messages[0].content.text  # type: ignore[union-attr]
    assert "run 1001 of the GitHub repository octo/app" in text
    assert "**Confidence**" in text


async def test_diagnosis_prompt_without_run_id(make_client: Callable[[], GitHubClient]):
    async with Client(create_server(make_client)) as client:
        prompt = await client.get_prompt("diagnose_ci_failure", {"owner": "o", "repo": "r"})

    assert "the most recent failed run" in prompt.messages[0].content.text  # type: ignore[union-attr]


async def test_diagnosis_guide_resource(make_client: Callable[[], GitHubClient]):
    async with Client(create_server(make_client)) as client:
        resources = (await client.list_resources()).resources
        content = await client.read_resource("ci-doctor://guide/diagnosis")

    assert [str(r.uri) for r in resources] == ["ci-doctor://guide/diagnosis"]
    assert "## Answer format" in content.contents[0].text  # type: ignore[union-attr]
