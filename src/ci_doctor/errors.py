"""Domain errors raised by CI-Doctor.

Every error carries a message written for the AI agent: it says what went wrong
and what the user can do about it. The MCP layer forwards these messages as-is.
"""

from __future__ import annotations

from datetime import UTC, datetime


class CIDoctorError(Exception):
    """Base class for all errors CI-Doctor reports to the agent."""


class ConfigurationError(CIDoctorError):
    """The server is not configured correctly (e.g. GITHUB_TOKEN is missing)."""


class AuthenticationError(CIDoctorError):
    """GitHub rejected the token (HTTP 401)."""


class PermissionDeniedError(CIDoctorError):
    """The token is valid but lacks a permission (HTTP 403 without rate limit)."""


class NotFoundError(CIDoctorError):
    """The repository, run or job does not exist or is not visible (HTTP 404)."""


class LogsExpiredError(CIDoctorError):
    """The job logs are no longer available (HTTP 410, retention period elapsed)."""


class RateLimitError(CIDoctorError):
    """The GitHub API rate limit is exhausted (HTTP 403/429)."""

    def __init__(self, reset_at: datetime | None = None) -> None:
        self.reset_at = reset_at
        when = f"at {reset_at.astimezone(UTC):%H:%M:%S} UTC" if reset_at else "in a few minutes"
        super().__init__(f"GitHub API rate limit exceeded. It resets {when}; retry after that.")


class GitHubAPIError(CIDoctorError):
    """Any other failure talking to GitHub (5xx, network error, bad payload)."""
