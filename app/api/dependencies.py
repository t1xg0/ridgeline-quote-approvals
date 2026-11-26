from fastapi import Depends, Header, Request

from app.core.config import load_rules
from app.core.exceptions import AppError
from app.integrations.reporting_reader import ReportingReader
from app.integrations.stock_client import StockClient
from app.services.quote_service import QuoteService


def get_session(request: Request):
    with request.app.state.sessions() as session:
        yield session


def get_reporting(request: Request):
    return ReportingReader(request.app.state.settings.reporting_dir)


def current_actor(x_user_id: str | None = Header(default=None), reporting=Depends(get_reporting)):
    if not x_user_id:
        raise AppError("X-User-ID header is required", 401)
    return reporting.actor(x_user_id)


def quote_service(request: Request, session=Depends(get_session), reporting=Depends(get_reporting)):
    rules = load_rules(request.app.state.settings.rules_path)
    return QuoteService(
        session,
        reporting,
        rules,
        StockClient(request.app.state.http, rules),
        request.app.state.clock,
    )
