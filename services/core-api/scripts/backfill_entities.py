#!/usr/bin/env python
"""Backfill the knowledge layer (people, places, events, objects) for existing stories.

Usage:
    cd services/core-api
    uv run python scripts/backfill_entities.py [options]

By default only published stories that have not been through extraction
(``knowledge_extracted_at`` is null) are processed, so an interrupted run is
resumed by running it again. Safe to repeat: entities, claims and evidence are
upserted by key and review marks are never touched.

Options:
    --dry-run         Print how many stories would be processed; write nothing
                      and call no model
    --limit N         Process at most N stories
    --legacy-id UUID  Only stories filed under this legacy
    --all             Also reprocess stories that were already processed
"""

import argparse
import asyncio
import logging
import sys
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

sys.path.insert(0, ".")

from app.config import get_settings
from app.database import normalize_async_db_url
from app.services.knowledge_backfill import run_backfill

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# Pause between stories to stay clear of Bedrock throttling.
DELAY_SECONDS = 0.5


async def backfill_entities(
    dry_run: bool = False,
    limit: int | None = None,
    legacy_id: UUID | None = None,
    include_processed: bool = False,
) -> int:
    """Run the backfill. Returns the process exit code."""
    settings = get_settings()

    if not settings.db_url:
        logger.error("DB_URL not configured")
        return 1

    if not dry_run and not settings.knowledge_extraction_enabled:
        logger.error("KNOWLEDGE_EXTRACTION_ENABLED is false")
        return 1

    try:
        db_url = normalize_async_db_url(settings.db_url)
    except ValueError:
        logger.error(f"Unsupported DB_URL format: {settings.db_url}")
        return 1

    engine = create_async_engine(db_url, echo=False)
    try:
        result = await run_backfill(
            async_sessionmaker(engine, expire_on_commit=False),
            model_id=settings.entity_extraction_model_id,
            dry_run=dry_run,
            limit=limit,
            legacy_id=legacy_id,
            include_processed=include_processed,
            delay_seconds=DELAY_SECONDS,
        )
    finally:
        await engine.dispose()

    if dry_run:
        print(f"[DRY RUN] {result.selected} stories would be processed")
        return 0

    print(
        f"Backfill complete: {result.selected} selected, {result.succeeded} succeeded, "
        f"{result.failed} failed, {result.skipped} skipped"
    )
    return 1 if result.failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Backfill the knowledge layer from existing stories"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the story count and exit; writes nothing, calls no model",
    )
    parser.add_argument("--limit", type=int, help="process at most N stories")
    parser.add_argument(
        "--legacy-id", type=UUID, help="only stories filed under this legacy"
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="also reprocess stories that were already processed",
    )
    args = parser.parse_args()
    sys.exit(
        asyncio.run(
            backfill_entities(
                dry_run=args.dry_run,
                limit=args.limit,
                legacy_id=args.legacy_id,
                include_processed=args.all,
            )
        )
    )


if __name__ == "__main__":
    main()
