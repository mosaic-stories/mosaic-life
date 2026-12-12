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


def test_failed_run_publishes_current_pair(runner, monkeypatch, tmp_path):
    target = tmp_path / "test-results/capture"
    target.mkdir(parents=True)
    for name in ("report.html", "report.json"):
        (target / name).write_text("previous run")
    monkeypatch.setitem(runner.__globals__, "run", lambda *a, **kw: "b" * 40)

    def fail(suite, folder):
        (Path(folder) / "pytest.xml").write_text(
            '<testsuite><testcase classname="tests.test_capture_journeys" '
            'name="test_private_capture_publication"><failure>private log</failure>'
            '</testcase></testsuite>'
        )
        raise subprocess.CalledProcessError(7, "pytest")

    monkeypatch.setitem(runner.__globals__, "execute", fail)
    with pytest.raises(subprocess.CalledProcessError) as error:
        runner()
    assert error.value.returncode == 7
    data = json.loads((target / "report.json").read_text())
    html = (target / "report.html").read_text()
    assert not data["ok"] and data["counts"]["failed"] > 0
    assert data["revision"] == "b" * 40 and data["revision"] in html
    assert ">failed</span>" in html and "private log" not in html


def test_render_failure_retains_json_only(runner, monkeypatch, tmp_path):
    target = tmp_path / "test-results/capture"
    target.mkdir(parents=True)
    (target / "report.html").write_text("previous pass")
    monkeypatch.setitem(runner.__globals__, "run", lambda *a, **kw: "c" * 40)
    monkeypatch.setitem(runner.__globals__, "execute", lambda *a: None)

    def broken_renderer(cmd, **kwargs):
        (Path(cmd[-1]) / "report.json").write_text('{"ok":true}')
        return subprocess.CompletedProcess(cmd, 1, stdout="")

    monkeypatch.setattr(subprocess, "run", broken_renderer)
    with pytest.raises(SystemExit, match="1"):
        runner()
    assert (target / "report.json").is_file()
    assert not (target / "report.html").exists()
