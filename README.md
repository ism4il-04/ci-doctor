# CI-Doctor

[![CI](https://github.com/ism4il-04/ci-doctor/actions/workflows/ci.yml/badge.svg)](https://github.com/ism4il-04/ci-doctor/actions/workflows/ci.yml)
[![Coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ism4il-04/ci-doctor/badges/coverage.json)](https://github.com/ism4il-04/ci-doctor/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue)](pyproject.toml)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**An MCP server that lets an AI agent (Claude) explain why your GitHub Actions pipeline failed.**

## The problem

A red CI build usually means scrolling through thousands of log lines (dependency
installs, setup steps, passing tests) to find the three lines that matter. CI-Doctor
gives an AI agent read-only access to your GitHub Actions runs. It returns the failed
job, the failed step and a log excerpt **cut around the error, with secrets masked**,
so the agent can answer *"why did my build fail, and how do I fix it?"* in seconds.

## How it works

```mermaid
flowchart LR
    U([You]) -- "Why did my last build fail?" --> C[Claude<br/>Desktop / Code]
    C -- MCP tool calls<br/>stdio --> S[CI-Doctor<br/>MCP server]
    S -- REST API<br/>read-only token --> G[(GitHub Actions)]
    G -- runs, jobs, raw logs --> S
    S -- "structured summary<br/>truncated + redacted log" --> C
    C -- "cause, file:line, fix, confidence" --> U
```

Inside the server, a raw log goes through three stages before it reaches the agent:

1. **Redaction**: tokens (GitHub, AWS, JWT, npm…), `Authorization` headers, credentials
   in URLs, private keys and `password=…`-style values become `[REDACTED]`.
2. **Cleaning**: timestamps, ANSI colours and huge lines are removed.
3. **Smart truncation**: the server keeps windows around error markers (`##[error]`,
   `FAILED`, `AssertionError`, `exit code`, tracebacks…) and the end of the log,
   within a line budget. Skipped parts become `... [N lines omitted] ...`.

## MCP tools

| Tool | What it returns |
|---|---|
| `list_failed_runs(owner, repo, limit=10)` | Latest failed runs: id, workflow, branch, commit, date, URL |
| `get_failed_jobs(owner, repo, run_id)` | Failed jobs of a run, each with the step that failed |
| `get_job_logs(owner, repo, job_id, max_lines=300)` | Log excerpt around the errors, secrets masked |
| `summarize_failure(owner, repo, run_id)` | Run + failed jobs + log excerpts in one structured payload |
| `classify_failure(owner, repo, run_id)` | Rule-based category (test failure, compilation, missing dependency, lint, timeout, infrastructure, **flaky test suspected**) with evidence and confidence |

It also provides a **prompt**, `diagnose_ci_failure`, and a **resource**,
`ci-doctor://guide/diagnosis`. Together they tell the agent how to diagnose and how to
answer: probable cause, file and line, evidence, suggested fix, confidence level.

All tools are read-only (`readOnlyHint`). `owner` and `repo` are checked against a
strict pattern before any HTTP request is made.

## Installation

Requires Python 3.11+.

```bash
git clone https://github.com/ism4il-04/ci-doctor.git
cd ci-doctor
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
```

### GitHub token (read-only)

Create a **fine-grained personal access token**: GitHub → Settings → Developer settings →
Personal access tokens → Fine-grained tokens.

- **Repository access**: only the repositories you want to diagnose.
- **Permissions**: `Actions: Read-only` and `Contents: Read-only`. Nothing else.

CI-Doctor reads the token from the `GITHUB_TOKEN` environment variable. You can also
copy `.env.example` to `.env` in the CI-Doctor folder (git-ignored). The server finds
that file even when an MCP client starts it from another project, so the token never
has to appear in your MCP configuration. A real environment variable wins over `.env`. The token is never
logged: `Settings.__repr__` hides it, and it is not forwarded when GitHub redirects log
downloads to its storage host.

## Use it with Claude

### Claude Code

With the token in CI-Doctor's `.env`:

```bash
claude mcp add ci-doctor --scope user -- /absolute/path/to/ci-doctor/.venv/bin/ci-doctor
```

Or pass it explicitly with `-e GITHUB_TOKEN=github_pat_xxx` before `--`.

On Windows the command is `C:\path\to\ci-doctor\.venv\Scripts\ci-doctor.exe`.
Check the connection with `/mcp` inside Claude Code.

### Claude Desktop

Add this to `claude_desktop_config.json` (Settings → Developer → Edit config), then
restart Claude Desktop. Add `"env": { "GITHUB_TOKEN": "..." }` if you do not use `.env`:

```json
{
  "mcpServers": {
    "ci-doctor": {
      "command": "/absolute/path/to/ci-doctor/.venv/bin/ci-doctor"
    }
  }
}
```

## Example conversation

Here the [demo workflow](demo/README.md) was run on this repository with the
`failing-test` scenario.

> **You:** Why did my last build on ism4il-04/ci-doctor fail?
>
> *Claude calls `list_failed_runs` → `summarize_failure` → `classify_failure`*
>
> **Claude:**
> **Probable cause**: `apply_discount` converts the price to an `int` before applying
> the discount, so the cents are lost: 19.99 becomes 19, and 19 × 0.9 = 17.10
> instead of 17.99.
>
> **Where**: `demo/shop/pricing.py:11`, caught by `demo/tests/test_pricing.py::test_discount_keeps_cents`.
>
> **Evidence**:
> ```
> E       AssertionError: assert Decimal('17.10') == Decimal('17.99')
> FAILED tests/test_pricing.py::test_discount_keeps_cents - AssertionError
> ```
> **Suggested fix**: compute on the `Decimal` directly:
> `discounted = price * (100 - percent) / 100`.
>
> **Confidence**: high. The step "Run pricing tests" failed on a deterministic assertion,
> and `classify_failure` reports `test_failure` with no flakiness signal.

## Development

```bash
pip install -e ".[dev]"
pytest                 # tests + coverage (fails under 80%)
ruff check . && ruff format --check .
```

### Test strategy

| Layer | File | How |
|---|---|---|
| Log truncation | `tests/test_logs.py` | Pure unit tests, including a realistic 890-line GitHub log |
| Secret masking | `tests/test_redact.py` | Positive cases (each secret shape) **and** negative cases (lines that must stay untouched) |
| Classification | `tests/test_classify.py` | One case per category, confidence levels, flakiness rules |
| GitHub client | `tests/test_github_client.py` | `respx`-mocked API: 401, 403, 404, 410, rate limits, timeouts, bad JSON, redirect without token leak |
| MCP tools | `tests/test_server.py` | **End to end**: a real MCP client talks to the server in-process; only GitHub is mocked |

No test touches the network. CI runs lint, then tests on Python 3.11 to 3.14, and
publishes the coverage badge from the `main` branch.

### Project layout

```
src/ci_doctor/
├── server.py         # MCP layer: tools, prompt, resource, error translation
├── service.py        # use cases (summarize, classify) independent from MCP
├── github_client.py  # async httpx client + HTTP error mapping
├── logs.py           # cleaning and smart truncation
├── redact.py         # secret masking
├── classify.py       # rule-based classification + flakiness detection
├── models.py         # pydantic models (= tool output schemas)
├── prompts.py        # diagnosis guide
├── config.py         # GITHUB_TOKEN / .env loading
└── errors.py         # domain errors with agent-friendly messages
```

## Known limitations

- **Regex-based**: the truncation and classification rules cover common Python, JS,
  Go, Rust and Java/Maven outputs. Unusual log formats fall back to "the end of the log"
  and the `unknown` category.
- **Redaction is best-effort**: it catches known token shapes and `key=value` secrets,
  not every possible secret. Some harmless values may be over-masked, such as a test
  password shown in an assertion.
- **Flakiness** is inferred at run level (same commit passed elsewhere, or the branch
  keeps flipping), not per test across history.
- `list_failed_runs` uses GitHub's `status=failure` filter, so `timed_out` and
  `startup_failure` runs are not listed. Their jobs are still analysed by the other tools.
- Logs are downloaded in full before truncation; very large logs use memory.
- `summarize_failure` fetches logs for at most 3 failed jobs; the others are listed in `note`.

## Possible improvements

- Per-test flakiness history (parse JUnit artifacts across runs).
- Read the source file around the failing line through the Contents API.
- Cache API responses (ETag / `If-None-Match`) to save rate limit.
- Support GitLab CI and other providers behind the same tool interface.
- Stream large logs instead of downloading them in full.

## License

[MIT](LICENSE)
