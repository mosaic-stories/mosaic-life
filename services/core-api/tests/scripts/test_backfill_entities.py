"""Tests for the ``scripts/backfill_entities.py`` command-line wrapper."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.services.knowledge_backfill import BackfillResult
from scripts import backfill_entities as script


def _settings(**overrides: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "db_url": "postgresql+asyncpg://u:p@localhost/db",
        "knowledge_extraction_enabled": True,
        "entity_extraction_model_id": "model-x",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.fixture
def run_backfill() -> AsyncMock:
    mock = AsyncMock(return_value=BackfillResult(selected=3, succeeded=3))
    engine = MagicMock()
    engine.dispose = AsyncMock()
    with (
        patch.object(script, "run_backfill", mock),
        patch.object(script, "create_async_engine", return_value=engine),
    ):
        yield mock


class TestBackfillEntities:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("failed", [0, 1, 3])
    async def test_exit_code_reports_batch_failures(
        self,
        run_backfill: AsyncMock,
        failed: int,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        run_backfill.return_value = BackfillResult(
            selected=3, succeeded=3 - failed, failed=failed
        )
        with patch.object(script, "get_settings", return_value=_settings()):
            assert await script.backfill_entities() == (1 if failed else 0)
        assert f"{failed} failed" in capsys.readouterr().out

    @pytest.mark.asyncio
    async def test_dry_run_prints_story_count_and_passes_options(
        self, run_backfill: AsyncMock, capsys: pytest.CaptureFixture[str]
    ) -> None:
        run_backfill.return_value = BackfillResult(selected=7, dry_run=True)
        legacy_id = uuid4()
        with patch.object(script, "get_settings", return_value=_settings()):
            code = await script.backfill_entities(
                dry_run=True, limit=5, legacy_id=legacy_id, include_processed=True
            )

        assert code == 0
        assert "7 stories would be processed" in capsys.readouterr().out
        kwargs = run_backfill.await_args.kwargs
        assert kwargs["dry_run"] is True
        assert kwargs["limit"] == 5
        assert kwargs["legacy_id"] == legacy_id
        assert kwargs["include_processed"] is True
        assert kwargs["model_id"] == "model-x"

    @pytest.mark.asyncio
    async def test_dry_run_does_not_require_extraction_flag(
        self, run_backfill: AsyncMock
    ) -> None:
        settings = _settings(knowledge_extraction_enabled=False)
        with patch.object(script, "get_settings", return_value=settings):
            assert await script.backfill_entities(dry_run=True) == 0

    @pytest.mark.asyncio
    async def test_real_run_refuses_when_extraction_disabled(
        self, run_backfill: AsyncMock
    ) -> None:
        settings = _settings(knowledge_extraction_enabled=False)
        with patch.object(script, "get_settings", return_value=settings):
            assert await script.backfill_entities() == 1
        run_backfill.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_requires_database_url(self, run_backfill: AsyncMock) -> None:
        with patch.object(script, "get_settings", return_value=_settings(db_url="")):
            assert await script.backfill_entities(dry_run=True) == 1
        run_backfill.assert_not_awaited()


class TestCommandLine:
    def test_flags_map_to_options(self) -> None:
        legacy_id = uuid4()
        argv = [
            "backfill_entities.py",
            "--dry-run",
            "--limit",
            "10",
            "--legacy-id",
            str(legacy_id),
            "--all",
        ]
        mock = AsyncMock(return_value=0)
        with (
            patch.object(sys, "argv", argv),
            patch.object(script, "backfill_entities", mock),
            pytest.raises(SystemExit) as exit_info,
        ):
            script.main()

        assert exit_info.value.code == 0
        mock.assert_called_once_with(
            dry_run=True, limit=10, legacy_id=legacy_id, include_processed=True
        )

    def test_defaults_process_unprocessed_stories_for_real(self) -> None:
        mock = AsyncMock(return_value=0)
        with (
            patch.object(sys, "argv", ["backfill_entities.py"]),
            patch.object(script, "backfill_entities", mock),
            pytest.raises(SystemExit),
        ):
            script.main()

        mock.assert_called_once_with(
            dry_run=False, limit=None, legacy_id=None, include_processed=False
        )
