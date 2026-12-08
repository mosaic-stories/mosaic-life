"""``python -m app.jobs``: the worker on its own, stopped by a signal."""

import asyncio
import signal
from typing import Any

import pytest

from app.config import get_settings
from app.jobs import __main__ as standalone
from app.jobs.sweeper import sweep_once
from app.jobs.worker import JobWorker

pytestmark = pytest.mark.asyncio


class SpyWorker:
    instances: list["SpyWorker"] = []

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.events: list[str] = []
        self.started = asyncio.Event()
        SpyWorker.instances.append(self)

    async def start(self) -> None:
        self.events.append("start")
        self.started.set()

    async def stop(self) -> None:
        self.events.append("stop")


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> type[SpyWorker]:
    SpyWorker.instances = []
    monkeypatch.setattr(standalone, "JobWorker", SpyWorker)
    return SpyWorker


async def test_build_worker_uses_the_settings_and_the_sweeper() -> None:
    settings = get_settings().model_copy(
        update={"jobs_worker_concurrency": 3, "jobs_shutdown_grace_seconds": 4.0}
    )

    worker = standalone.build_worker(settings)

    assert isinstance(worker, JobWorker)
    assert (worker.concurrency, worker.grace_seconds) == (3, 4.0)
    assert worker.sweep is sweep_once


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
async def test_a_stop_signal_stops_the_worker(
    spy: type[SpyWorker], sig: signal.Signals
) -> None:
    previous = signal.getsignal(sig)
    task = asyncio.create_task(standalone.run(get_settings()))
    while not spy.instances:
        await asyncio.sleep(0)
    (worker,) = spy.instances
    await asyncio.wait_for(worker.started.wait(), timeout=5)
    assert worker.events == ["start"]
    # The handler is installed; raising the signal cannot kill the test run.
    assert signal.getsignal(sig) not in (signal.SIG_DFL, previous)

    signal.raise_signal(sig)
    await asyncio.wait_for(task, timeout=5)

    assert worker.events == ["start", "stop"]


async def test_setting_stop_ends_the_run(spy: type[SpyWorker]) -> None:
    stop = asyncio.Event()
    task = asyncio.create_task(standalone.run(get_settings(), stop=stop))
    while not spy.instances:
        await asyncio.sleep(0)
    await asyncio.wait_for(spy.instances[0].started.wait(), timeout=5)

    stop.set()
    await asyncio.wait_for(task, timeout=5)

    assert spy.instances[0].events == ["start", "stop"]
