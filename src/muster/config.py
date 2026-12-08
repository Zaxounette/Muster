from __future__ import annotations

import os
import re
import uuid
from pathlib import Path
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DEV_TENANT = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e"
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)

# Secrets are usually mounted as files in container deployments. Every core
# field listed here accepts MUSTER_<FIELD>_FILE as a path in addition to
# MUSTER_<FIELD>, and a mounted file wins. Connector settings are not declared
# here (v0.56.0): each plugin declares its own, and any MUSTER_<NAME> or
# MUSTER_<NAME>_FILE that is not a core field becomes a setting (see
# _plugin_settings), so plugin secrets can be mounted files too.
SECRET_FILE_FIELDS: tuple[str, ...] = (
    "database_url",
    "api_tokens",
    "bootstrap_admin_password",
    "secret_key",
)


class Settings(BaseSettings):
    """12-factor config. Every field is overridable with a MUSTER_ prefixed env var."""

    model_config = SettingsConfigDict(env_prefix="MUSTER_", env_file=".env", extra="allow")

    # production by default: "dev" relaxes protections (private outbound
    # destinations, no insecure-cookie warning), so local development and tests
    # set it on purpose.
    env: str = "production"
    log_level: str = "INFO"

    # api:    HTTP only, no scheduler or startup polls.
    # worker: scheduler only, no HTTP; run `python -m muster.worker`.
    # all:    one process for compose/SMB (the historical behaviour).
    mode: Literal["api", "worker", "all"] = "all"
    run_migrations: bool = True

    # postgresql+psycopg://user:pass@host:5432/baseline  or  sqlite+pysqlite:///./baseline.db
    database_url: str = "sqlite+pysqlite:///./baseline.db"

    spec_path: str = "specs/acme.yaml"
    custom_checks_dir: str = ""
    tenant: str = DEFAULT_DEV_TENANT
    tenant_name: str = ""

    @field_validator("tenant")
    @classmethod
    def _validate_tenant_uuid4(cls, value: str) -> str:
        cleaned = value.strip().lower()
        try:
            parsed = uuid.UUID(cleaned)
        except ValueError as exc:
            raise ValueError(f"MUSTER_TENANT must be a valid UUID v4 (got {value!r})") from exc
        if parsed.version != 4 or str(parsed) != cleaned:
            raise ValueError(f"MUSTER_TENANT must be a canonical lowercase UUID v4 (got {value!r})")
        return str(parsed)

    # A grant not used for this many days is an unused_grant finding.
    usage_days: int = 90
    # The IdP profile attribute that holds the hire date (people directory).
    hire_date_attribute: str = "hireDate"
    # How long after leaving a person's access is still checked. A grant that
    # comes back inside the window is retained access again.
    leaver_watch_days: int = 30
    # Thresholds (days) for dormant or unrotated service credentials.
    service_credential_dormant_days: int = 90
    service_credential_max_age_days: int = 180
    # A connector with no successful read for this long is a root cause
    # (MUSTER_CONNECTOR_STALE_MINUTES). The default is the detection SLA.
    connector_stale_minutes: int = 60
    # Vendor request budgets for this server, requests per minute: "okta=120,slack=20".
    # Unset vendors keep the connector defaults; 0 means no budget.
    vendor_budgets: str = ""
    # Connector secrets pasted in the dashboard are encrypted with this Fernet
    # key (comma-separated keys rotate; the first encrypts). Empty: only
    # references (env:NAME, file:/path) can be stored.
    secret_key: str = ""
    # file: references must point under this directory; empty turns them off.
    secret_file_dir: str = ""
    # Send to private or internal addresses (connector URLs).
    allow_private_destinations: bool = False
    # How long a mover's old access stays watched after its removal is proven.
    mover_watch_days: int = 30
    # Development tenant only: include the scripted leavers and movers.
    demo_data_lifecycle: bool = True

    # Bearer tokens for /api/v1, comma separated. In legacy mode an empty
    # value means an open API, which refuses to start unless
    # allow_open_api is set. Supported in every auth mode for machine
    # callers and CI.
    api_tokens: str = ""
    # Let legacy mode with no API token start anyway (a local demo or
    # test only): anyone who can reach the port then has every permission.
    allow_open_api: bool = False

    # legacy: static MUSTER_API_TOKENS only, and an open API when none are set
    #         (the historical behaviour; keep for existing installs and tests).
    # team:   sessions, tenant API tokens and static tokens. Every call
    #         needs a principal; local admin login is enabled.
    auth_mode: Literal["legacy", "team"] = "legacy"
    # Static tokens are trusted operators by default. Point this at a lower
    # role if they are only used by read-only automation.
    api_token_role: str = "tenant_admin"  # noqa: S105
    default_role: str = "viewer"

    # Server-side sessions. Only a SHA-256 hash of the cookie token is stored.
    # Secure defaults to true; set MUSTER_SESSION_COOKIE_SECURE=false for plain
    # HTTP dev servers and tests.
    session_cookie_name: str = "muster_session"
    csrf_cookie_name: str = "muster_csrf"
    session_cookie_secure: bool = True
    session_idle_minutes: int = 480
    session_absolute_minutes: int = 60 * 24 * 7

    # Local bootstrap admin. The CLI (`python -m muster.admin`) is the
    # normal path; these are for automated first boot on a fresh database.
    bootstrap_admin_email: str = ""
    bootstrap_admin_password: str = ""

    # Cadence tiers, in seconds. Fast (2m) covers push/app reads, medium (15m)
    # covers IAM and federation, full (6h) is the SLA backstop.
    scheduler_enabled: bool = True
    run_on_startup: bool = True
    tier_fast_seconds: int = 120
    tier_medium_seconds: int = 900
    tier_full_seconds: int = 21600
    # Grant history is audit data, so it is kept forever by default. A positive
    # value prunes periods that ended more than this many days ago (open
    # periods are never pruned).
    history_retention_days: int = 0
    # Synthetic tenant only: back-fill scripted, labelled history (hire dates,
    # past breakages and fixes) anchored on the database's findings, so history
    # views have realistic timelines. Ignored by real plugins.
    synthetic_history: bool = True

    # Connector selection. MUSTER_PLUGINS is an explicit list (e.g.
    # "okta,workspace,gcp,slack"); when empty, MUSTER_CONNECTORS picks the preset.
    # none (default): no connector; admins add them in the dashboard (Settings >
    # Connectors). Zero connectors is a normal state: nothing is read and the
    # dashboard says so.
    # demo_data: only the synthetic tenant (hard-coded in connectors/demo_data*.py), for
    # development and demos; it needs no credentials.
    # live: the plugins that join the live preset, configured from the environment.
    connectors: Literal["none", "demo_data", "live"] = "none"
    plugins: str = ""

    # Vendor status pages / RSS feeds. Public, read-only, no vendor credentials.
    # Incidents add context to findings; they never change a verdict.
    # Polls only happen for apps whose chain has failures (drifted or
    # unverifiable grants), and never more than once per app per interval.
    status_enabled: bool = True
    status_interval_seconds: int = 300
    status_min_interval_seconds: int = 300
    status_timeout_seconds: float = 10.0

    # Container listen port. Cloud Run injects PORT, so we honour both.
    port: int = 8080
    # No cross-origin reads by default. The dashboard is served from
    # the same origin and development uses the Vite proxy. Name origins only
    # for another site that must call the API from a browser.
    cors_origins: str = ""

    # Built dashboard. When the directory exists it is served at / and /
    # redirects to /tests; otherwise / keeps the JSON service descriptor. The
    # container sets this explicitly; `npm run build` produces frontend/dist.
    frontend_dir: str = "frontend/dist"

    @model_validator(mode="after")
    def _plugin_settings(self) -> Settings:
        """Connector settings: every MUSTER_<NAME> that is not a core field, as text.

        The plugin that reads a setting types it (plugin_setting). A
        MUSTER_<NAME>_FILE wins over MUSTER_<NAME>; a file that cannot be read stops
        the start, like a core secret file.
        """
        extra = self.__pydantic_extra__ if self.__pydantic_extra__ is not None else {}
        core = set(type(self).model_fields)
        for env_name, value in os.environ.items():
            if not env_name.startswith("MUSTER_"):
                continue
            # A setting whose own name ends in _file (google_service_account_file)
            # keeps its value as given; the _FILE read below adds the file content.
            name = env_name[len("MUSTER_"):].lower()
            if name not in core and name not in extra:
                extra[name] = value
        for env_name, path_str in os.environ.items():
            if not env_name.startswith("MUSTER_") or not env_name.endswith("_FILE") or not path_str:
                continue
            name = env_name[len("MUSTER_"):-5].lower()
            if name in core:
                continue  # core secrets: _read_secret_files
            try:
                extra[name] = Path(path_str).read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ValueError(f"{env_name} is set but {path_str} is unreadable: {exc}") from exc
        if self.__pydantic_extra__ is None:
            object.__setattr__(self, "__pydantic_extra__", extra)
        return self

    @model_validator(mode="after")
    def _read_secret_files(self) -> Settings:
        for field in SECRET_FILE_FIELDS:
            env_name = f"MUSTER_{field.upper()}_FILE"
            path_str = os.environ.get(env_name)
            if not path_str:
                continue
            path = Path(path_str)
            try:
                value = path.read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ValueError(
                    f"{env_name} is set but {path} is unreadable: {exc}"
                ) from exc
            if not value:
                raise ValueError(f"{env_name} points at an empty file: {path}")
            setattr(self, field, value)
        return self

    @property
    def runs_pollers(self) -> bool:
        """Whether this process should own scheduled work."""
        return self.mode in ("all", "worker")


settings = Settings()


def tenant_display_name(tenant_id: str | None = None) -> str:
    """Human-readable workspace name for UI display (never a raw UUID)."""
    explicit = settings.tenant_name.strip()
    if explicit and not _UUID_RE.match(explicit):
        return explicit
    tid = (tenant_id or settings.tenant or "").strip()
    if tid.lower() == DEFAULT_DEV_TENANT:
        return "Acme Corp"
    if not tid or _UUID_RE.match(tid):
        return "Default workspace"
    return tid
