"""Fail closed before unsafe startup and preserve evidence when startup fails."""

import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest


@pytest.fixture
def runner(monkeypatch, tmp_path):
    script = Path(__file__).parents[2] / "scripts/check-capture"
    main = runpy.run_path(str(script))["main"]
    monkeypatch.setitem(main.__globals__, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", [str(script)])
    monkeypatch.delenv("DB_URL", raising=False)
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    return main


def test_reject_supplied_db_before_startup(runner, monkeypatch):
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://localhost/developer")
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **kw: pytest.fail("started process")
    )
    with pytest.raises(SystemExit, match="2"):
        runner()


def test_startup_failure_cleans_up_and_reports_missing_results(
    runner, monkeypatch, tmp_path
):
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    commands = []

    def simulate(*args, **env):
        if args[0] == "git":
            return "a" * 40
        commands.append(args)
        if "config" in args:
            env = {"LITELLM_BASE_URL": "http://vision:8000", "STORAGE_BACKEND": "local"}
            return json.dumps(
                {
                    "networks": {},
                    "volumes": {},
                    "services": {"core-api": {"environment": env}},
                }
            )
        if "up" in args:
            raise subprocess.CalledProcessError(17, args)

    monkeypatch.setitem(runner.__globals__, "run", simulate)
    with pytest.raises(subprocess.CalledProcessError) as error:
        runner()
    assert error.value.returncode == 17
    start, cleanup = commands[-2:]
    assert "down" in cleanup and "-v" in cleanup
    assert start[start.index("-p") + 1] == cleanup[cleanup.index("-p") + 1]
    assert "unresolved" in summary.read_text()
    assert not json.loads((tmp_path / "test-results/capture/report.json").read_text())[
        "ok"
    ]
