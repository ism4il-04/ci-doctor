"""Mask secrets in CI logs before they are sent to the agent.

GitHub already replaces registered secrets with '***', but tokens can still leak
(a secret built at runtime, a credential echoed by a tool, a URL with a password).
This module is a second line of defence: it replaces anything that looks like a
credential with a placeholder.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

REDACTED = "[REDACTED]"

# Values that are secrets by their shape alone.
_TOKEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),  # GitHub classic tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b"),  # GitHub fine-grained tokens
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),  # AWS access key ids
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),  # Google API keys
    re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b"),  # Slack tokens
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b"),  # OpenAI/Anthropic-style API keys
    re.compile(r"\bnpm_[A-Za-z0-9]{36}\b"),  # npm tokens
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),  # JWT
)

_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL
)

# "Authorization: Bearer xyz" -> keep the scheme, hide the credential.
_AUTH_HEADER = re.compile(
    r"(?i)\b(authorization:\s*(?:bearer|token|basic)\s+)(?!\[REDACTED\])[^\s'\"]+"
)

# "https://user:password@host" -> hide user and password.
_URL_CREDENTIALS = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/:@]+:[^\s/@]+@")

# "DB_PASSWORD=hunter2", "api_key: abc", '"secret": "abc"' -> keep the key, hide the value.
_KEY_VALUE = re.compile(
    r"""(?ix)
    (?P<key>\b[\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key
        |private[_-]?key|client[_-]?secret|credentials?)[\w.-]*["']?)
    (?P<sep>\s*[:=]\s*)
    (?P<quote>["']?)
    (?P<value>(?!\[REDACTED\]|\*\*\*)[^\s"',;]{3,})
    """
)


@dataclass(frozen=True)
class RedactionResult:
    """Redacted text and how many secrets were masked."""

    text: str
    count: int


def redact_secrets(text: str) -> RedactionResult:
    """Replace credentials found in `text` with [REDACTED] and count them."""
    count = 0

    def sub(pattern: re.Pattern[str], replacement: str, source: str) -> str:
        nonlocal count
        result, n = pattern.subn(replacement, source)
        count += n
        return result

    text = sub(_PRIVATE_KEY, REDACTED, text)
    for pattern in _TOKEN_PATTERNS:
        text = sub(pattern, REDACTED, text)
    text = sub(_AUTH_HEADER, rf"\1{REDACTED}", text)
    text = sub(_URL_CREDENTIALS, rf"\1{REDACTED}@", text)
    text = sub(_KEY_VALUE, rf"\g<key>\g<sep>\g<quote>{REDACTED}", text)
    return RedactionResult(text=text, count=count)
