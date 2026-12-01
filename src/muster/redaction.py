"""Credentials out of logs and stored evidence (security review Q7, #9).

One set of patterns for every place that writes text we did not write
ourselves: log lines (``muster.main._RedactingFilter`` on the handler, so
every logger, uvicorn's access log too), vendor responses kept as evidence
(``Stage.raw``, history, change events), connector errors and test reads.

Each pattern keeps the name of the field and replaces only the value, so the
text still says what was there.
"""

from __future__ import annotations

import re

MARK = "[redacted]"

# Names whose value is a credential, in JSON ("name": "value") and in
# query or form strings (name=value).
_CREDENTIAL_FIELDS = (
    r"access_token|refresh_token|id_token|client_secret|private_key|password|passwd|secret|"
    r"api[_-]?key|apikey|token|signing_secret|session_token|assertion|code_verifier"
)

PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # A private key block, also inside a JSON string with escaped line breaks.
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), MARK),
    # Authorization schemes: Bearer, Okta SSWS, Basic.
    (re.compile(r"(?i)\b(bearer|ssws|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + MARK),
    # Tenant API tokens (and legacy PATs).
    (re.compile(r"\bmuster_(?:tok|pat)_[A-Za-z0-9_-]{12,}"), MARK),
    # Slack tokens (bot, user, app-level, refresh, config).
    (re.compile(r"\bxox[a-z]-[A-Za-z0-9-]{8,}"), MARK),
    (re.compile(r"\bxapp-[A-Za-z0-9-]{8,}"), MARK),
    # JWTs (ID tokens, assertions): three base64url parts, the first a JSON header.
    (re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}"), MARK),
    # Fernet ciphertexts (gAAAAA...).
    (re.compile(r"\bgAAAAA[A-Za-z0-9_-]{20,}={0,2}"), MARK),
    # HTTP Cookie / Set-Cookie headers and session/CSRF cookie values.
    (re.compile(r"(?i)\b((?:set-)?cookie\s*:\s*)([^\r\n]+)"), r"\1" + MARK),
    (re.compile(r"(?i)\b(muster_(?:session|csrf)=)([^;\s\"'&]+)"), r"\1" + MARK),
    # Sensitive HTTP headers (X-Api-Key, X-Auth-Token, X-Csrf-Token).
    (re.compile(r"(?i)\b(x-(?:api-key|auth-token|csrf-token)\s*:\s*)([^\r\n\s,;]+)"), r"\1" + MARK),
    # "name": "value" in JSON.
    (re.compile(r'(?i)("(?:' + _CREDENTIAL_FIELDS + r')"\s*:\s*)"(?:[^"\\]|\\.)*"'), r'\1"' + MARK + '"'),
    # 'name': 'value' in Python dict reprs.
    (re.compile(r"(?i)('(?:" + _CREDENTIAL_FIELDS + r")'\s*:\s*)'(?:[^'\\]|\\.)*'"), r"\1'" + MARK + "'"),
    # name: value in YAML or colon-delimited text (unquoted values).
    (re.compile(r"(?i)(?<![A-Za-z0-9_\"'])(" + _CREDENTIAL_FIELDS + r")(\s*:\s*)(?!\[redacted\]|[\"'])([^\s,;\}\"'\r\n#]+)"), r"\1\2" + MARK),
    # name=value in a query or form string.
    (re.compile(r"(?i)\b(" + _CREDENTIAL_FIELDS + r")=([^&\s\"']+)"), r"\1=" + MARK),
    # The OIDC callback: the authorization code and the state (uvicorn access log).
    (re.compile(r"(?i)([?&](?:code|state|session_state)=)[^&\s\"']+"), r"\1" + MARK),
)


def redact(text: str, limit: int | None = None) -> str:
    """The text with every credential replaced; cut to ``limit`` characters when given."""
    for pattern, replacement in PATTERNS:
        text = pattern.sub(replacement, text)
    return text if limit is None else text[:limit]
