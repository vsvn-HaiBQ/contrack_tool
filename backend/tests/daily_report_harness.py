"""Isolated web harness: production routes/auth, SQLite DB, in-memory Redis substitute.

No live Box/Codex accounts are used. Can also serve the real Vue build for browser checks.
"""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.session_store import session_store
from app.core.security import hash_password
from app.db import Base, get_db
from app.models import AuditLog, BoxIntegrationSetting, Role, SystemSetting, User, UserSettings, Version
from app.modules.auth.router import router as auth_router
from app.modules.box.router import router as box_router
from app.modules.daily_report.router import router
from app.modules.daily_report.models import DailyAnalysisJob, DailyFollowUp, DailyReport, DailyReportSource, DailyTicketAlias
from app.modules.settings.router import router as settings_router
from app.modules.users.router import router as users_router
from app.modules.versions.router import router as versions_router
from app.modules.users.service import ensure_default_roles


@compiles(JSONB, "sqlite")
def jsonb_sqlite(type_, compiler, **kw):
    return "JSON"


@compiles(INET, "sqlite")
def inet_sqlite(type_, compiler, **kw):
    return "TEXT"


class WebHarness:
    def __init__(self, url="sqlite://"):
        pool = {"poolclass": StaticPool} if url == "sqlite://" else {}
        self.engine = create_engine(url, connect_args={"check_same_thread": False}, **pool)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        tables = [Role, User, Version, UserSettings, SystemSetting, BoxIntegrationSetting, AuditLog,
                  DailyReportSource, DailyReport, DailyTicketAlias, DailyFollowUp, DailyAnalysisJob]
        Base.metadata.create_all(self.engine, tables=[m.__table__ for m in tables])
        with self.sessions() as db:
            ensure_default_roles(db)
            if not db.query(User).first():
                db.add_all([User(username="daily-pm", password_hash=hash_password("DailyReport-test-123!"), role="admin"),
                            User(username="daily-member", password_hash=hash_password("DailyReport-test-123!"), role="dev")])
                db.commit()
        self.tokens = {}
        self.patches = ExitStack()
        self.patches.enter_context(patch.object(session_store, "set", lambda k, v: self.tokens.update({k: v})))
        self.patches.enter_context(patch.object(session_store, "get", lambda k: self.tokens.get(k)))
        self.patches.enter_context(patch.object(session_store, "delete", lambda k: self.tokens.pop(k, None)))
        cache = {}
        cache_client = SimpleNamespace(get=cache.get, setex=lambda k, ttl, v: cache.update({k: v}),
                                       delete=lambda k: cache.pop(k, None))
        self.patches.enter_context(patch.object(session_store, "_client", lambda: cache_client))
        self.patches.enter_context(patch("app.modules.daily_report.analysis.SessionLocal", self.sessions))
        # PostgreSQL-only settings DDL is already covered by the created SQLite table.
        self.patches.enter_context(patch("app.modules.settings.service.ensure_system_settings", lambda db: None))
        self.app = FastAPI()
        for route in [auth_router, users_router, settings_router, versions_router, box_router, router]:
            self.app.include_router(route, prefix="/api")

        def db_dependency():
            with self.sessions() as db:
                yield db
        self.app.dependency_overrides[get_db] = db_dependency
        frontend = Path(__file__).resolve().parents[2] / "frontend" / "dist"

        @self.app.get("/{path:path}")
        def web(path: str):
            if path.startswith("api/"):
                raise HTTPException(404)
            candidate = (frontend / path).resolve()
            if frontend.resolve() in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(frontend / "index.html")

    def close(self):
        self.patches.close()
        self.engine.dispose()


if __name__ == "__main__":
    import uvicorn
    from app.core.config import settings
    # Exercise real background failure from the web, without contacting a provider.
    import os
    settings.daily_codex_command = "" if os.environ.get("DAILY_TEST_LOCAL_CODEX") else "contrack-test-missing-codex"
    settings.daily_codex_model = "test-only-no-provider"
    # Browser startup makes concurrent requests: each needs its own SQLite connection.
    with TemporaryDirectory(prefix="contrack-daily-report-test-") as temp:
        harness = WebHarness(f"sqlite:///{Path(temp) / 'reports.db'}")
        try:
            uvicorn.run(harness.app, host="127.0.0.1", port=8019)
        finally:
            harness.close()
