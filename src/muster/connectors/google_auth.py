from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import jwt

from ..config import Settings
from .http import vendor_client
from .plugin import plugin_setting

WORKSPACE_SCOPES = [
    "https://www.googleapis.com/auth/admin.directory.group.readonly",
    "https://www.googleapis.com/auth/admin.directory.user.readonly",
]
GCP_SCOPES = [
    "https://www.googleapis.com/auth/cloud-platform.read-only",
]
GOOGLE_SCOPES = WORKSPACE_SCOPES + GCP_SCOPES


# #39: the key file names its token endpoint. Send the signed assertion only to Google's.
GOOGLE_TOKEN_HOSTS = frozenset({"oauth2.googleapis.com", "accounts.google.com"})
DEFAULT_GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"  # noqa: S105


def _google_token_uri(value: object) -> str:
    uri = str(value or DEFAULT_GOOGLE_TOKEN_URI)
    parsed = urlparse(uri)
    if parsed.scheme != "https" or parsed.hostname not in GOOGLE_TOKEN_HOSTS or parsed.port not in (None, 443):
        raise ValueError("the Google service-account key names a token_uri that is not Google's")
    return uri


class GoogleTokenProvider:
    """Service-account JWT bearer flow, cached until just before expiry.

    Kept local so the image does not need a vendor SDK (google-auth needs the
    requests transport). PyJWT signs; this code only sets the RFC 7523 claims
    (audit #39: a wrapper over a trusted library, accepted with tests).
    """

    def __init__(
        self,
        service_account_file: str = "",
        scopes: list[str] | None = None,
        client: httpx.Client | None = None,
        info: dict[str, Any] | None = None,
        subject: str = "",
    ) -> None:
        self._info = dict(info) if info is not None else json.loads(
            Path(service_account_file).read_text(encoding="utf-8"))
        self._info["token_uri"] = _google_token_uri(self._info.get("token_uri"))
        self._scopes = " ".join(scopes or GOOGLE_SCOPES)
        self._subject = subject.strip()
        self._client = client or vendor_client("google-oauth", timeout=15, methods=frozenset({"GET", "POST"}))
        self._token: str | None = None
        self._expires_at: float = 0

    def __call__(self) -> str:
        if self._token and time.monotonic() < self._expires_at - 60:  # #40: a clock change cannot extend it
            return self._token

        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": self._info["client_email"],
            "scope": self._scopes,
            "aud": self._info["token_uri"],
            "iat": now,
            "exp": now + 3600,
        }
        if self._subject:
            claims["sub"] = self._subject
        assertion = jwt.encode(
            claims, self._info["private_key"], algorithm="RS256",
            headers={"kid": self._info.get("private_key_id", "")},
        )
        response = self._client.post(
            self._info["token_uri"],
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
        )
        response.raise_for_status()
        payload = response.json()
        self._token = payload["access_token"]
        self._expires_at = time.monotonic() + int(payload.get("expires_in", 3600))
        return self._token


TokenProvider = Callable[[], str]


def google_token(settings: Settings, scopes: list[str] | None = None, subject: str = "") -> GoogleTokenProvider:
    """A token provider from the pasted key (JSON) or the key file."""
    raw = plugin_setting(settings, "google_service_account_json") or ""
    if raw.strip():
        try:
            info = json.loads(raw)
        except ValueError:
            raise ValueError("the Google service-account key is not valid JSON") from None
        return GoogleTokenProvider(scopes=scopes, info=info, subject=subject)
    return GoogleTokenProvider(plugin_setting(settings, "google_service_account_file"), scopes=scopes, subject=subject)
