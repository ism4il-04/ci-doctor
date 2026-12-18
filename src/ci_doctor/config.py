"""Runtime configuration, read from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

from ci_doctor.errors import ConfigurationError

DEFAULT_API_URL = "https://api.github.com"
# Repository root when installed from a clone (pip install -e .): src/ci_doctor/ -> ../..
PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    """Settings needed to talk to the GitHub API."""

    token: str
    api_url: str = DEFAULT_API_URL

    def __repr__(self) -> str:  # never leak the token in logs or tracebacks
        return f"Settings(token='***', api_url={self.api_url!r})"


def load_env_files(project_root: Path = PROJECT_ROOT) -> None:
    """Load .env files without overriding real environment variables.

    Looks in the current directory first, then in the CI-Doctor project folder: an
    MCP client starts the server from the user's own project, not from this one.
    """
    load_dotenv(find_dotenv(usecwd=True), override=False)
    project_env = project_root / ".env"
    if project_env.is_file():
        load_dotenv(project_env, override=False)


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Build Settings from `env` (defaults to os.environ after loading a .env file).

    Raises ConfigurationError if GITHUB_TOKEN is missing or empty.
    """
    if env is None:
        load_env_files()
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
