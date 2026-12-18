"""Tests of configuration loading."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from ci_doctor.config import DEFAULT_API_URL, load_env_files, load_settings
from ci_doctor.errors import ConfigurationError


def test_reads_token_and_default_url():
    settings = load_settings({"GITHUB_TOKEN": "  abc  "})

    assert settings.token == "abc"
    assert settings.api_url == DEFAULT_API_URL


def test_custom_api_url_is_normalised():
    settings = load_settings({"GITHUB_TOKEN": "abc", "GITHUB_API_URL": "https://ghe.local/api/v3/"})

    assert settings.api_url == "https://ghe.local/api/v3"


@pytest.mark.parametrize("env", [{}, {"GITHUB_TOKEN": ""}, {"GITHUB_TOKEN": "   "}])
def test_missing_token_is_a_clear_error(env: dict[str, str]):
    with pytest.raises(ConfigurationError, match="GITHUB_TOKEN is not set"):
        load_settings(env)


def test_repr_never_shows_the_token():
    settings = load_settings({"GITHUB_TOKEN": "ghp_supersecret"})

    assert "supersecret" not in repr(settings)


def test_reads_process_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_TOKEN", "from-env")

    assert load_settings().token == "from-env"


def test_env_file_of_the_project_is_loaded_from_any_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    project, elsewhere = tmp_path / "ci-doctor", tmp_path / "other-project"
    project.mkdir()
    elsewhere.mkdir()
    (project / ".env").write_text("GITHUB_TOKEN=from-project-env\n", encoding="utf-8")
    monkeypatch.chdir(elsewhere)  # MCP clients start the server from the user's project
    monkeypatch.setenv("GITHUB_TOKEN", "placeholder")  # so monkeypatch restores it afterwards
    monkeypatch.delenv("GITHUB_TOKEN")

    load_env_files(project)

    assert os.environ["GITHUB_TOKEN"] == "from-project-env"


def test_real_environment_wins_over_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / ".env").write_text("GITHUB_TOKEN=from-file\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "from-env")

    load_env_files(tmp_path)

    assert os.environ["GITHUB_TOKEN"] == "from-env"
