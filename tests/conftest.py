"""Shared fixtures. No test ever reaches the real GitHub API: respx intercepts httpx."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import respx

from ci_doctor.github_client import GitHubClient

API_URL = "https://api.github.com"
TOKEN = "test-token"


@pytest.fixture
def gh_api() -> respx.MockRouter:
    """A respx router standing in for api.github.com. Unmatched requests fail the test."""
    return respx.MockRouter(base_url=API_URL, assert_all_called=False)


@pytest.fixture
def make_client(gh_api: respx.MockRouter):
    """Factory of GitHubClient instances wired to the mocked API (no network, no TLS setup)."""

    def factory() -> GitHubClient:
        return GitHubClient(TOKEN, API_URL, transport=httpx.MockTransport(gh_api.async_handler))

    return factory


@pytest.fixture
async def client(make_client) -> AsyncIterator[GitHubClient]:
    async with make_client() as github:
        yield github
