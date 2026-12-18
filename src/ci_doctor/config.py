"""Runtime configuration, read from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from dotenv import load_dotenv

from ci_doctor.errors import ConfigurationError

DEFAULT_API_URL = "https://api.github.com"


@dataclass(frozen=True)
class Settings:
    """Settings needed to talk to the GitHub API."""

    token: str
    api_url: str = DEFAULT_API_URL

    def __repr__(self) -> str:  # never leak the token in logs or tracebacks
        return f"Settings(token='***', api_url={self.api_url!r})"


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Build Settings from `env` (defaults to os.environ after loading a .env file).

    Raises ConfigurationError if GITHUB_TOKEN is missing or empty.
    """
    if env is None:
        load_dotenv(override=False)  # real environment variables win over .env
        env = os.environ
    token = env.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise ConfigurationError(
            "GITHUB_TOKEN is not set. Create a read-only fine-grained token "
            "(Actions: read, Contents: read) and expose it as the GITHUB_TOKEN "
            "environment variable of the CI-Doctor MCP server."
        )
    api_url = env.get("GITHUB_API_URL", "").strip() or DEFAULT_API_URL
    return Settings(token=token, api_url=api_url.rstrip("/"))
