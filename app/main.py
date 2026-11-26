from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm.exc import StaleDataError

from app.api.routes import approvals, audit, quotes
from app.core.clock import Clock
from app.core.config import Settings
from app.core.exceptions import AppError
from app.database.session import create_database


def create_app(
    settings: Settings | None = None, *, stock_transport=None, clock: Clock | None = None
) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        engine, sessions = create_database(settings.database_url)
        application.state.sessions = sessions
        application.state.settings = settings
        application.state.clock = clock or Clock(settings.current_time)
        with httpx.Client(
            base_url=settings.stock_api_url,
            transport=stock_transport,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            application.state.http = client
            try:
                yield
            finally:
                engine.dispose()

    application = FastAPI(
        title="Ridgeline Quote Approvals",
        version="0.1.0",
        lifespan=lifespan,
        description="Read-only pricing/stock integration; all quotes require human approval. "
        "Demo identity uses X-User-ID. No endpoint sends quotes or writes to SAP.",
    )

    @application.exception_handler(AppError)
    async def business_error(_request: Request, exc: AppError):
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

    @application.exception_handler(StaleDataError)
    @application.exception_handler(IntegrityError)
    async def conflict(_request: Request, _exc: Exception):
        return JSONResponse(
            status_code=409, content={"detail": "Concurrent change; reload and retry"}
        )

    @application.exception_handler(OperationalError)
    async def database_unavailable(_request: Request, _exc: Exception):
        return JSONResponse(
            status_code=503, content={"detail": "Database temporarily unavailable; retry"}
        )

    @application.get("/health", tags=["health"])
    def health():
        return {"status": "ok"}

    for router in (quotes.router, approvals.router, audit.router):
        application.include_router(router)
    return application


app = create_app()
