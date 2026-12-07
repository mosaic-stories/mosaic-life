"""Run the job worker on its own: ``uv run python -m app.jobs``.

This is design D2 (b): the same claim loops and sweeper the API lifespan runs,
in a process of their own. ``JOBS_WORKER_ENABLED`` does not apply here (running
this command is the choice); set it to ``false`` on the API instead, so jobs
are not also run there. SIGTERM or SIGINT stops claiming and gives running
handlers ``JOBS_SHUTDOWN_GRACE_SECONDS`` before their jobs are released.
"""

import asyncio
import importlib
import logging
import signal

from ..config import Settings, get_settings
from ..logging import configure_logging
from ..observability.tracing import configure_tracing
from .sweeper import sweep_once
from .worker import JobWorker

logger = logging.getLogger(__name__)

STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)


def build_worker(settings: Settings) -> JobWorker:
    """The worker the settings describe, with the sweeper."""
    return JobWorker(
        concurrency=settings.jobs_worker_concurrency,
        grace_seconds=settings.jobs_shutdown_grace_seconds,
        sweep=sweep_once,
    )


def load_kinds() -> None:
    """Register the kinds the API registers.

    A kind registers when its feature module is imported, and ``app.main``
    imports every feature, so this process claims exactly what the API would.
    """
    importlib.import_module("app.main")


async def run(settings: Settings, *, stop: asyncio.Event | None = None) -> None:
    """Run the worker until SIGTERM/SIGINT (or ``stop`` is set), then stop it."""
    stop = stop or asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in STOP_SIGNALS:
        loop.add_signal_handler(sig, stop.set)
    worker = build_worker(settings)
    try:
        await worker.start()
        await stop.wait()
    finally:
        for sig in STOP_SIGNALS:
            loop.remove_signal_handler(sig)
        await worker.stop()


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    configure_tracing(
        app=None,
        service_name="core-api",
        environment=settings.env,
        otlp_endpoint=settings.otel_exporter_otlp_endpoint,
        debug=settings.otel_debug,
    )
    load_kinds()
    logger.info("jobs.standalone_start", extra={"env": settings.env})
    asyncio.run(run(settings))
    logger.info("jobs.standalone_stop")


if __name__ == "__main__":
    main()
