"""The app lifespan starts and stops the job worker behind JOBS_WORKER_ENABLED."""

import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from app import main
from app.config import get_settings

pytestmark = pytest.mark.asyncio


class SpyWorker:
    """Stands in for ``JobWorker``: records how the lifespan drives it."""

    instances: list["SpyWorker"] = []
    stop_error: Exception | None = None

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.events: list[str] = []
        SpyWorker.instances.append(self)

    async def start(self) -> None:
        self.events.append("start")

    async def stop(self) -> None:
        self.events.append("stop")
        if SpyWorker.stop_error is not None:
            raise SpyWorker.stop_error


@pytest.fixture
def lifespan_env(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    SpyWorker.instances = []
    SpyWorker.stop_error = None

    async def idle_cleanup(stop_event: asyncio.Event) -> None:
        await stop_event.wait()

    monkeypatch.setattr(main, "JobWorker", SpyWorker)
    monkeypatch.setattr(main, "run_storage_cleanup_worker", idle_cleanup)
    monkeypatch.setattr(main, "configure_tracing", lambda **_: None)
    monkeypatch.setattr(main, "configure_logging", lambda *_: None)

    def configure(**overrides: Any) -> None:
        settings = get_settings().model_copy(update=overrides)
        monkeypatch.setattr(main, "get_settings", lambda: settings)

    return configure


async def test_worker_starts_and_stops_with_the_app(
    lifespan_env: Callable[..., None],
) -> None:
    lifespan_env(
        jobs_worker_enabled=True,
        jobs_worker_concurrency=3,
        jobs_shutdown_grace_seconds=7.0,
    )
    async with main.lifespan(main.app):
        (worker,) = SpyWorker.instances
        assert worker.events == ["start"]
        assert worker.kwargs == {
            "concurrency": 3,
            "grace_seconds": 7.0,
            "sweep": main.sweep_once,
        }
    assert worker.events == ["start", "stop"]


async def test_nothing_starts_when_disabled(
    lifespan_env: Callable[..., None],
) -> None:
    lifespan_env(jobs_worker_enabled=False)
    async with main.lifespan(main.app):
        assert SpyWorker.instances == []
    assert SpyWorker.instances == []


async def test_a_failing_stop_is_logged_not_raised(
    lifespan_env: Callable[..., None], caplog: pytest.LogCaptureFixture
) -> None:
    lifespan_env(jobs_worker_enabled=True)
    SpyWorker.stop_error = RuntimeError("boom")
    with caplog.at_level("ERROR", logger="app.main"):
        async with main.lifespan(main.app):
            pass
    assert SpyWorker.instances[0].events == ["start", "stop"]
    assert any(r.message == "jobs.worker_stop_failed" for r in caplog.records)


async def test_tests_run_with_the_worker_off() -> None:
    assert get_settings().jobs_worker_enabled is False
