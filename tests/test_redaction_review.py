"""#9, area 5: logs and evidence redaction (security review Q7, 2026-11-24).

Vendor responses and errors are stored as evidence (``Stage.raw``, history,
change events) and written to the logs. Neither may hold a credential: a
bearer or API token, a Slack token, an OAuth access or refresh token, a JWT,
a private key, or a client secret.
"""

from __future__ import annotations

import io
import logging

import pytest

from muster.health import redact
from muster.main import _RedactingFilter, configure_logging

SECRETS = {
    "bearer header": ("Authorization: Bearer ya29.a0AfH6SMBxyzSECRETTOKEN123", "ya29.a0AfH6SMBxyzSECRETTOKEN123"),
    "okta ssws": ("Authorization: SSWS 00abcdefghijklmnopqrstuvwxyz0123456789AB", "00abcdefghijklmnopqrstuvwxyz"),
    "slack bot": ("token " + "xoxb" + "-1234567890-0987654321-AbCdEfGhIjKlMnOp", "xoxb" + "-1234567890"),
    "slack app": ("xapp" + "-1-A0123456789-1234567890123-abcdefabcdef0123", "xapp" + "-1-A0123456789"),
    "json access token": ('{"access_token": "ya29.c.b0AXv0zSECRET", "expires_in": 3599}', "ya29.c.b0AXv0zSECRET"),
    "json refresh token": ('{"refresh_token":"1//0gSECRETrefresh"}', "1//0gSECRETrefresh"),
    "json client secret": ('{"client_secret": "' + 'GOCSPX' + '-SECRETvalue123"}', "GOCSPX" + "-SECRETvalue123"),
    "json password": ('{"password": "hunter2hunter2"}', "hunter2hunter2"),
    "jwt": ("id_token eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlc2lnbmF0dXJl",
            "eyJzdWIiOiIxMjM0NTY3ODkwIn0"),
    "private key json": ('{"private_key": "-----BEGIN PRIVATE KEY-----\\nMIIEvQIBADANBgkq\\n-----END PRIVATE KEY-----\\n"}',
                         "MIIEvQIBADANBgkq"),
    "query token": ("GET /x?api_key=sk_live_SECRET123&x=1", "sk_live_SECRET123"),
    "tenant api token": ("token muster_tok_AbCdEfGhIjKlMnOpQrStUvWx", "muster_tok_AbCdEfGhIjKlMnOpQrStUvWx"),
}


@pytest.mark.parametrize("name", sorted(SECRETS))
def test_redact_removes_each_kind_of_credential(name):
    text, secret = SECRETS[name]
    out = redact(text, limit=10_000)
    assert secret not in out, out
    assert "[redacted]" in out


def test_redact_keeps_ordinary_text():
    text = 'GET /api/v1/users?limit=200 HTTP 403 {"errorCode": "E0000006", "state": "ACTIVE"}'
    assert redact(text, limit=10_000) == text


def _log(message: str, *args: object) -> str:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s [%(name)s] %(message)s"))
    handler.addFilter(_RedactingFilter())
    logger = logging.getLogger("test.redaction.text")
    logger.handlers, logger.propagate = [handler], False
    logger.warning(message, *args)
    return stream.getvalue()


def test_every_log_line_is_redacted():
    out = _log("observe failed for %s: %s", "okta", "401 for Bearer abcdefghijklmnopSECRET")
    assert "abcdefghijklmnopSECRET" not in out and "[redacted]" in out


def test_the_app_logging_setup_redacts():
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    try:
        configure_logging()
        assert any(isinstance(f, _RedactingFilter) for h in root.handlers for f in h.filters)
    finally:
        root.handlers, _ = saved[0], root.setLevel(saved[1])


def test_a_directory_account_is_stored_without_credentials():
    from datetime import datetime

    from muster.directory import _row

    row = _row("acme", "okta", "okta", "00u1", "ann@acme.test", "Ann", "ACTIVE",
               '{"profile": {"email": "ann@acme.test"}, "session_token": "SECRETsession123"}', datetime(2026, 11, 24))
    assert "SECRETsession123" not in row.raw and "ann@acme.test" in row.raw
