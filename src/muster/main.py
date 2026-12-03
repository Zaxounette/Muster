from __future__ import annotations

import asyncio
import functools
import logging
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from . import __version__
from .account import router as account_router
from .api import get_spec, router
from .auth import ensure_bootstrap_admin
from .auth import router as auth_router
from .capabilities import router as capabilities_router
from .changes import router as changes_router
from .config import settings
from .connector_store import router as connector_store_router
from .connectors import (
    ConnectorError,
    World,
    collect_status_sources,
    discover_plugins,
    selected_ids,
)
from .coverage import router as coverage_router
from .db import get_session_factory, head_revision, init_db, schema_revision
from .directory import router as directory_router
from .extensions import register_extensions
from .finding_types import router as finding_types_router
from .gaps import router as gaps_router
from .groups import router as groups_router
from .inventory import router as inventory_router
from .leavers import router as leavers_router
from .models import utcnow
from .redaction import redact
from .remediation import router as remediation_router
from .scheduler import tier_intervals, tier_loop
from .security import OpenApiRefused, check_open_api
from .service import reconcile
from .setup import router as setup_router
from .spec import Spec
from .spec_api import baselines_router
from .spec_api import findings_router as mover_fix_router
from .spec_api import router as spec_router
from .status import collect_status
from .tokens import router as tokens_router
from .users import router as users_router

log = logging.getLogger("muster")

DEV_ENV_WARNING = (
    "MUSTER_ENV=dev: outbound requests may reach private and internal addresses, "
    "and some warnings are off. Local development only; the default is production."
)


def _redact_arg(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact(str(value))


class _RedactingFilter(logging.Filter):
    """Ensure credentials and tokens never appear in log output (Q7)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        elif record.msg is not None:
            record.msg = redact(str(record.msg))
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(_redact_arg(a) for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {k: _redact_arg(v) for k, v in record.args.items()}
            else:
                record.args = _redact_arg(record.args)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.exc_info and record.exc_info != (None, None, None):
            formatted = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
            record.exc_text = redact(formatted)
            record.exc_info = None
        return True


@functools.lru_cache(maxsize=1)
def _cached_head_revision() -> str | None:
    return head_revision()


def _collect_initial_status(sources: list[Any]) -> None:
    session = get_session_factory()()
    try:
        collect_status(session, sources)
    except Exception:
        log.exception("initial vendor status collection failed")
    finally:
        session.close()


def _run_startup_reconcile(spec: Spec, world: World) -> None:
    session = get_session_factory()()
    try:
        summary = reconcile(session, spec, world, scope="full")
        log.info("startup reconcile %s: %s grants", summary.run_id, summary.grants)
    except Exception:  # a vendor error must not stop the start; the scheduler retries
        log.exception("startup reconcile failed; the next scheduled pass retries")
    finally:
        session.close()


def _collect_dynamic_status_once() -> None:
    from .connector_store import effective_settings

    session = get_session_factory()()
    try:
        sources = collect_status_sources(effective_settings(session))
        if sources:
            collect_status(session, sources)
    finally:
        session.close()


async def _dynamic_status_loop(interval_seconds: int) -> None:
    """Poll vendor status pages, picking up connectors added after startup."""
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await asyncio.to_thread(_collect_dynamic_status_once)
        except Exception:
            log.exception("scheduled status collection failed")


def configure_logging() -> None:
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    if not root.handlers:
        logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    redactor = _RedactingFilter()
    for handler in root.handlers:
        if not any(isinstance(f, _RedactingFilter) for f in handler.filters):
            handler.addFilter(redactor)


def _seed_dev_history(spec: Spec) -> None:
    plugins = discover_plugins()
    for plugin_id in selected_ids(settings):
        plugin = plugins.get(plugin_id)
        if plugin is None or plugin.dev_seed is None:
            continue
        session = get_session_factory()()
        try:
            touched = plugin.dev_seed(session, spec, utcnow())
            if touched:
                log.info("synthetic history for %s: %s periods written or extended", plugin_id, touched)
        except Exception:
            session.rollback()
            log.exception("synthetic history seeding failed for %s", plugin_id)
        finally:
            session.close()


def _warn_if_file_differs() -> None:
    """An edited file is not applied silently: say so."""
    from . import specstore

    session = get_session_factory()()
    try:
        row = specstore.latest(session)
        text_content = specstore.read_file()
        if row is not None and text_content is not None and specstore.sha256(text_content) != row.sha256:
            log.warning(
                "spec: %s differs from live version %s; the database version is used "
                "(publish the file in the product to apply changes)",
                settings.spec_path, row.version,
            )
    finally:
        session.close()


class DashboardFiles(StaticFiles):
    """The built dashboard served at root (/). A page URL such as /tests/rc/<id>
    gets index.html, so deep links, Back and refresh work. Unknown /api/* paths
    return JSON 404, and missing static assets (paths with a file extension) stay 404."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        normalized = path.replace("\\", "/").lstrip("/")
        if normalized == "api" or normalized.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404 or "." in normalized.rsplit("/", 1)[-1]:
                raise
            return await super().get_response("index.html", scope)
        except OSError:
            # Windows refuses some page ids as file names (a grant id has ':'):
            # such a path is never a file, so it is a page URL.
            return await super().get_response("index.html", scope)


CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
    "frame-ancestors 'none'"
)
API_DOC_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc"})


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        # #27: never serve an open API by accident, whatever MUSTER_ENV says.
        try:
            open_api_warning = check_open_api()
        except OpenApiRefused as refused:
            log.error("%s", refused)
            raise
        if open_api_warning:
            log.warning("%s", open_api_warning)
        # #88: say which environment runs, and what dev relaxes.
        log.info("MUSTER_ENV=%s", settings.env)
        if settings.env == "dev":
            log.warning("%s", DEV_ENV_WARNING)
        from .connector_store import ensure_dev_secret_key

        ensure_dev_secret_key(settings)
        # Finding types (v0.57.0): a bad catalog or an undeclared type stops the
        # start here, with the reason, not in the middle of a pass.
        from .finding_types import catalog

        catalog()

        await asyncio.to_thread(init_db)
        # The live spec: imports the file as version 1 on an empty database.
        spec = get_spec()
        _warn_if_file_differs()

        # First boot on an empty database: create the local admin from
        # environment variables, then stop trusting those variables.
        session = get_session_factory()()
        try:
            ensure_bootstrap_admin(session)
        finally:
            session.close()

        if settings.auth_mode == "team" and not settings.bootstrap_admin_email:
            log.warning(
                "MUSTER_AUTH_MODE=team but no bootstrap admin is configured; "
                "create an account with `python -m muster.admin create-user`"
            )
        if not settings.session_cookie_secure and settings.env != "dev":
            log.warning(
                "MUSTER_SESSION_COOKIE_SECURE=false while MUSTER_ENV=%s: session cookies "
                "are sent over plain HTTP",
                settings.env,
            )

        # Connectors can be managed in the dashboard: build from the effective
        # config, and let the tier loops rebuild when it changes.
        from .connector_store import effective_settings, world_for
        _boot = get_session_factory()()
        try:
            eff = effective_settings(_boot)
            # None when no connector is enabled: a normal state. Passes start
            # reading once an admin adds one in Settings > Integrations.
            world = world_for(_boot) if settings.runs_pollers else None
            if world is None and settings.runs_pollers:
                log.info("no integration is enabled; add one in Settings > Integrations")
        finally:
            _boot.close()

        # Vendor status is independent of reconcile: even with the scheduler
        # off, one collection at boot lets the API explain itself.
        status_sources = collect_status_sources(eff) if settings.status_enabled else []
        if status_sources and settings.runs_pollers:
            await asyncio.to_thread(_collect_initial_status, status_sources)

        if spec.tenant != settings.tenant:
            log.error(
                "the spec's tenant is %r but MUSTER_TENANT is %r: the dashboard will show nothing; "
                "set MUSTER_TENANT=%s",
                spec.tenant, settings.tenant, spec.tenant,
            )

        if world is not None:
            required_apps = {
                target.app for baseline in spec.baselines for target in baseline.grants
            }
            missing_apps = required_apps - world.supported_apps()
            if missing_apps:
                raise ConnectorError(
                    "spec declares apps no plugin covers: "
                    + ", ".join(sorted(missing_apps))
                    + "; selected plugins cover "
                    + (", ".join(sorted(world.supported_apps())) or "nothing")
                )

        if settings.run_on_startup and settings.runs_pollers and world is not None:
            await asyncio.to_thread(_run_startup_reconcile, spec, world)

        # Development tenants may back-fill labelled synthetic history after
        # the first pass anchored the real periods. Real plugins have no hook.
        if settings.synthetic_history and settings.runs_pollers:
            await asyncio.to_thread(_seed_dev_history, spec)

        tasks: list[asyncio.Task[None]] = []
        if settings.scheduler_enabled and settings.runs_pollers:
            for scope, interval in tier_intervals():
                if interval > 0:
                    tasks.append(asyncio.create_task(tier_loop(scope, interval, None)))
                    log.info("tier %s every %ss", scope, interval)
            if settings.status_enabled and settings.status_interval_seconds > 0:
                tasks.append(asyncio.create_task(
                    _dynamic_status_loop(settings.status_interval_seconds)
                ))
                log.info("vendor status every %ss", settings.status_interval_seconds)

        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

    enable_docs = settings.env == "dev"
    app = FastAPI(
        title="Muster",
        version=__version__,
        summary="Read-only birthright access monitor",
        lifespan=lifespan,
        docs_url="/docs" if enable_docs else None,
        redoc_url="/redoc" if enable_docs else None,
        openapi_url="/openapi.json" if enable_docs else None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        # Q6 (#9): the browser's own guard against injected scripts.
        # The API docs pages load their scripts from a CDN, so they keep none.
        if not (enable_docs and request.url.path in API_DOC_PATHS):
            response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        return response

    app.include_router(auth_router)
    app.include_router(capabilities_router)
    app.include_router(account_router)
    app.include_router(tokens_router)
    app.include_router(inventory_router)
    app.include_router(groups_router)
    app.include_router(gaps_router)
    app.include_router(changes_router)
    app.include_router(spec_router)
    app.include_router(baselines_router)
    app.include_router(setup_router)
    app.include_router(users_router)
    app.include_router(finding_types_router)
    app.include_router(remediation_router)
    app.include_router(mover_fix_router)
    app.include_router(leavers_router)
    app.include_router(directory_router)
    app.include_router(connector_store_router)
    app.include_router(coverage_router)
    app.include_router(router)

    # Mount any installed optional extensions (e.g. private Team package).
    register_extensions(app)

    # The dashboard is a static build. Missing dist/ is not an error: the API
    # still runs, and / keeps returning the service descriptor.
    frontend_dir = Path(settings.frontend_dir)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, Any]:
        return {"status": "ok", "version": __version__}

    @app.get("/readyz", tags=["ops"], response_model=None)
    def readyz() -> JSONResponse | dict[str, Any]:
        try:
            session = get_session_factory()()
            try:
                session.execute(text("SELECT 1"))
            finally:
                session.close()
        except Exception as exc:
            log.warning("readyz database check failed: %s", exc)
            return JSONResponse(
                status_code=503,
                content={"status": "not ready", "detail": "database unavailable"},
            )

        current, head = schema_revision(), _cached_head_revision()
        if current != head:
            return JSONResponse(
                status_code=503,
                content={"status": "not ready", "schema": current, "head": head},
            )
        return {"status": "ready", "schema": current}

    @app.get("/ui", include_in_schema=False)
    @app.get("/ui/{path:path}", include_in_schema=False)
    def legacy_ui_redirect(request: Request, path: str = "") -> RedirectResponse:
        cleaned = path.lstrip("/")
        target = "/tests" if cleaned in ("", "home") else f"/{cleaned}"
        if request.url.query:
            target = f"{target}?{request.url.query}"
        return RedirectResponse(url=target, status_code=308)

    @app.get("/", include_in_schema=False, response_model=None)
    def root(request: Request) -> RedirectResponse | dict[str, str]:
        if frontend_dir.is_dir():
            target = f"/tests?{request.url.query}" if request.url.query else "/tests"
            return RedirectResponse(url=target, status_code=307)
        body = {"service": "muster", "overview": "/api/v1/overview"}
        if enable_docs:
            body["docs"] = "/docs"
        return body

    if frontend_dir.is_dir():
        app.mount(
            "/",
            DashboardFiles(directory=frontend_dir, html=True),
            name="ui",
        )
        log.info("serving dashboard from %s at /", frontend_dir.resolve())

    return app


if TYPE_CHECKING:
    app: FastAPI

_app: FastAPI | None = None


def __getattr__(name: str) -> Any:
    global _app
    if name == "app":
        if _app is None:
            _app = create_app()
        return _app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
