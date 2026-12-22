"""FastAPI application factory for the PatchTally orchestrator."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .api.routes import create_router
from .config import Settings
from .database import Base, build_engine, build_session_factory
from .watcher import NotificationStore, RepoWatcher


def create_app(
    settings: Optional[Settings] = None,
    *,
    ledger_path: Optional[Path] = None,
) -> FastAPI:
    cfg = settings or Settings.from_env()
    engine = build_engine(cfg.database_url)
    Base.metadata.create_all(bind=engine)
    session_factory = build_session_factory(engine)

    def get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    resolved_ledger = ledger_path or Path(os.getenv("ORCHESTRATOR_LEDGER", "orchestrator_ledger.jsonl"))
    notification_store = NotificationStore(resolved_ledger.parent / "notifications.json")
    watcher = RepoWatcher(
        project_paths=cfg.project_paths,
        allowed_projects=cfg.allowed_projects,
        store=notification_store,
        interval_s=cfg.watch_interval_s,
        native_notifications=cfg.native_notifications,
    )
    app = FastAPI(title="PatchTally Orchestrator", version="0.2.0a1")
    app.state.watcher = watcher
    watcher.start()
    @app.middleware("http")
    async def response_headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path == "/":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
            )
        if "authorization" in request.headers:
            response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(
        create_router(
            settings=cfg,
            get_db=get_db,
            ledger_path=resolved_ledger,
            notification_store=notification_store,
            watcher=watcher,
        )
    )
    dist = Path(__file__).resolve().parents[1] / "web/dist"
    if (dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=dist, html=True), name="dashboard")
    return app

