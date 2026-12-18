"""Builders for fake GitHub API payloads, shaped like the real REST responses."""

from __future__ import annotations

from typing import Any


def make_run(run_id: int = 1001, **overrides: Any) -> dict[str, Any]:
    run: dict[str, Any] = {
        "id": run_id,
        "name": "CI",
        "display_title": "Fix login form",
        "workflow_id": 42,
        "run_number": 17,
        "run_attempt": 1,
        "event": "push",
        "status": "completed",
        "conclusion": "failure",
        "head_branch": "main",
        "head_sha": "a1b2c3d4e5f6",
        "head_commit": {"message": "Fix login form\n\nLonger body text."},
        "created_at": "2026-12-01T10:00:00Z",
        "html_url": f"https://github.com/octo/app/actions/runs/{run_id}",
    }
    run.update(overrides)
    return run


def make_step(number: int, name: str, conclusion: str = "success") -> dict[str, Any]:
    return {"number": number, "name": name, "status": "completed", "conclusion": conclusion}


def make_job(
    job_id: int = 2001,
    run_id: int = 1001,
    name: str = "test",
    conclusion: str = "failure",
    steps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if steps is None:
        steps = [
            make_step(1, "Set up job"),
            make_step(2, "Install dependencies"),
            make_step(3, "Run tests", "failure" if conclusion == "failure" else "success"),
            make_step(4, "Upload report", "skipped"),
        ]
    return {
        "id": job_id,
        "run_id": run_id,
        "name": name,
        "status": "completed",
        "conclusion": conclusion,
        "started_at": "2026-12-01T10:00:05Z",
        "completed_at": "2026-12-01T10:02:00Z",
        "html_url": f"https://github.com/octo/app/actions/runs/{run_id}/job/{job_id}",
        "runner_name": "GitHub Actions 3",
        "steps": steps,
    }


def runs_page(*runs: dict[str, Any]) -> dict[str, Any]:
    return {"total_count": len(runs), "workflow_runs": list(runs)}


def jobs_page(*jobs: dict[str, Any]) -> dict[str, Any]:
    return {"total_count": len(jobs), "jobs": list(jobs)}
