from __future__ import annotations

import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_TMP = tempfile.mkdtemp(prefix="bw-tests-")

# Must be set before muster.config is imported.
# MUSTER_TEST_DATABASE_URL runs the suite on another database, for example the
# Postgres service in CI (#66). Its schema is dropped and made again first, so
# the database name must contain "test".
_TEST_DB_URL = os.environ.get("MUSTER_TEST_DATABASE_URL", "").strip()
os.environ["MUSTER_DATABASE_URL"] = _TEST_DB_URL or f"sqlite+pysqlite:///{_TMP}/test.db"


def _reset_postgres(url: str) -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    name = make_url(url).database or ""
    if "test" not in name:
        raise RuntimeError(
            f"MUSTER_TEST_DATABASE_URL names database {name!r}; the tests drop its schema, "
            "so its name must contain 'test'"
        )
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()


if _TEST_DB_URL.startswith("postgresql"):
    _reset_postgres(_TEST_DB_URL)
os.environ["MUSTER_SPEC_PATH"] = str(ROOT / "specs" / "acme.yaml")
# Most tests call the API in legacy mode with no token (#27 needs this on purpose).
# Tests run as local development (#88: the code default is production).
os.environ["MUSTER_ENV"] = "dev"
os.environ["MUSTER_ALLOW_OPEN_API"] = "true"
os.environ["MUSTER_SCHEDULER_ENABLED"] = "false"
# The default is no connector; tests run on the synthetic tenant.
os.environ.setdefault("MUSTER_CONNECTORS", "demo_data")
os.environ["MUSTER_RUN_ON_STARTUP"] = "false"
# Synthetic dev history is exercised explicitly in test_synthetic_history.py.
os.environ["MUSTER_SYNTHETIC_HISTORY"] = "false"
# The demo data world's leavers and movers are exercised in test_leavers.py and test_movers.py.
os.environ["MUSTER_DEMO_DATA_LIFECYCLE"] = "false"
# TestClient speaks plain HTTP; production defaults to Secure cookies.
os.environ["MUSTER_SESSION_COOKIE_SECURE"] = "false"
# Keep test behaviour independent of whether a local dashboard build exists.
os.environ["MUSTER_FRONTEND_DIR"] = str(ROOT / "frontend" / ".missing-for-tests")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from muster.api import get_spec  # noqa: E402
from muster.connectors import DemoDataWorld  # noqa: E402
from muster.db import get_session_factory, init_db  # noqa: E402
from muster.main import app  # noqa: E402
from muster.service import reconcile  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def seeded_db():
    init_db()
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), DemoDataWorld())
    finally:
        session.close()


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client
