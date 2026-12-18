"""Unit tests of secret masking. All secrets below are fake."""

from __future__ import annotations

import pytest

from ci_doctor.redact import REDACTED, redact_secrets

GH_CLASSIC = "ghp_" + "a" * 36
GH_FINE = "github_pat_" + "B1" * 20
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"


@pytest.mark.parametrize(
    "secret",
    [
        GH_CLASSIC,
        "ghs_" + "Z9" * 18,
        GH_FINE,
        "AKIAIOSFODNN7EXAMPLE",
        "AIza" + "x" * 35,
        "xoxb-1234567890-abcdefghij",
        "sk-" + "k" * 40,
        "npm_" + "n" * 36,
        JWT,
    ],
)
def test_token_shapes_are_masked(secret: str):
    result = redact_secrets(f"using credential {secret} now")

    assert secret not in result.text
    assert result.text == f"using credential {REDACTED} now"
    assert result.count == 1


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("DB_PASSWORD=hunter22", f"DB_PASSWORD={REDACTED}"),
        ("password: s3cr3t!", f"password: {REDACTED}"),
        ('{"client_secret": "abc123xyz"}', f'{{"client_secret": "{REDACTED}"}}'),
        ("export API_KEY='zzz-999'", f"export API_KEY='{REDACTED}'"),
        ("aws_secret_access_key = wJalrXUtnFEMI", f"aws_secret_access_key = {REDACTED}"),
    ],
)
def test_key_value_secrets_keep_the_key(line: str, expected: str):
    assert redact_secrets(line).text == expected


def test_authorization_header():
    result = redact_secrets("curl -H 'Authorization: Bearer abc.def.ghi' https://x")

    assert result.text == f"curl -H 'Authorization: Bearer {REDACTED}' https://x"


def test_credentials_in_url():
    result = redact_secrets("git clone https://bot:pa55word@github.com/octo/app.git")

    assert result.text == f"git clone https://{REDACTED}@github.com/octo/app.git"


def test_private_key_block_spanning_lines():
    key = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\nIBAAK\n-----END RSA PRIVATE KEY-----"
    log = f"before\n{key}\nafter"

    result = redact_secrets(log)

    assert result.text == f"before\n{REDACTED}\nafter"
    assert "MIIEow" not in result.text


def test_counts_every_secret():
    log = f"token={GH_CLASSIC}\npassword=hunter22\nAuthorization: token {GH_FINE}"

    result = redact_secrets(log)

    assert GH_CLASSIC not in result.text and GH_FINE not in result.text
    assert "hunter22" not in result.text
    assert result.count == 3


@pytest.mark.parametrize(
    "line",
    [
        "Run actions/checkout@v4",
        "password: ***",  # already masked by GitHub
        f"token: {REDACTED}",  # idempotent
        "Error: password must be at least 8 characters",
        "assert 200 == 401",
        "https://github.com/octo/app/actions/runs/1",
    ],
)
def test_harmless_lines_are_untouched(line: str):
    result = redact_secrets(line)

    assert result.text == line
    assert result.count == 0
