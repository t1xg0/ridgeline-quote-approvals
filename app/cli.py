import argparse
import json
from pathlib import Path

import httpx

from app.core.clock import Clock
from app.core.config import ROOT, Settings, load_rules
from app.database.session import create_database
from app.integrations.reporting_reader import ReportingReader
from app.integrations.stock_client import StockClient
from app.schemas.quote import DraftBatch
from app.services.quote_service import QuoteService

SAMPLE_TIME = "2026-10-12T09:30:00-05:00"


def main():
    parser = argparse.ArgumentParser(
        description="Process drafts through the same service used by the API"
    )
    parser.add_argument("--input", type=Path, default=ROOT / "data-pack_platform/draft_quotes.json")
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/routing_results.json")
    parser.add_argument(
        "--as-of", help="Explicit business clock; sample time is 2026-10-12T09:30:00-05:00"
    )
    parser.add_argument("--user", default="S01")
    args = parser.parse_args()
    settings = Settings.from_env()
    clock = Clock(args.as_of or settings.current_time)
    rules = load_rules(settings.rules_path)
    reporting = ReportingReader(settings.reporting_dir)
    batch = DraftBatch.model_validate_json(args.input.read_text())
    engine, sessions = create_database(settings.database_url)
    try:
        with (
            sessions() as session,
            httpx.Client(base_url=settings.stock_api_url, trust_env=False) as client,
        ):
            results = QuoteService(
                session, reporting, rules, StockClient(client, rules), clock
            ).process(
                batch.drafts,
                reporting.actor(args.user),
            )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        # Atomic replacement avoids a partially written deliverable if interrupted.
        temporary = args.output.with_suffix(".tmp")
        temporary.write_text(
            json.dumps([result.model_dump(mode="json") for result in results], indent=2) + "\n"
        )
        temporary.replace(args.output)
        print(f"Processed {len(results)} drafts -> {args.output}")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
