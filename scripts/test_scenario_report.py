import json

import pytest
import scenario_report as sr


def test_pilot_ids():
    links = sr.read_links(sr.MAPPING)
    assert set(sr.inventory(sr.SPEC.read_text())) == set(links)
    letter = links["A contributor can capture written pages", "Three pages of a letter"]
    for project in ["desktop", "phone"]:
        assert (
            f"playwright:{project}::capture-letter.spec.ts::capture a three-page letter"
            in letter
        )
    publication = links[
        "A capture is private to its member", "Another member's snapshot"
    ]
    assert (
        "pytest:tests/test_capture_journeys.py::test_private_capture_publication"
        in publication
    )
    for name in ["Draft deleted", "Export"]:
        ownership = links["Captures follow the member's data", name]
        assert (
            "pytest:tests/test_capture_journeys.py::test_capture_export_and_draft_deletion"
            in ownership
        )


def test_duplicates_and_empty_links(tmp_path):
    with pytest.raises(ValueError, match="Ambiguous"):
        sr.inventory("### Requirement: R\n#### Scenario: X\n#### Scenario: X")
    mapping = tmp_path / "mapping.json"
    for data in ['{"R": {}, "R": {}}', '{"R": {"X": []}}']:
        mapping.write_text(data)
        with pytest.raises(ValueError):
            sr.read_links(mapping)


def test_runner_reports(tmp_path):
    (tmp_path / "pytest.xml").write_text(
        '<testsuite><testcase classname="tests.test_a.TestAPI" name="test_a[1]"/>'
        '<testcase classname="tests.test_a" name="test_b"><skipped/></testcase>'
        '<testcase classname="tests.test_a" name="test_c"><failure>private</failure></testcase></testsuite>'
    )
    (tmp_path / "vitest.json").write_text(
        '{"testResults":[{"name":"/work/apps/web/src/a.ts","assertionResults":'
        '[{"fullName":"panel opens","status":"passed"}]}]}'
    )
    (tmp_path / "playwright.json").write_text(
        '{"suites":[{"title":"a.spec.ts","specs":[{"title":"read","tests":'
        '[{"projectName":"phone","expectedStatus":"passed","results":[{"status":"passed"}],'
        '"annotations":[{"type":"draft_ms","description":"17"}]}]}]}]}'
    )
    results = sr.unique(sr.results(tmp_path))
    assert results["pytest:tests/test_a.py::test_b"]["status"] == "skipped"
    assert results["pytest:tests/test_a.py::test_c"]["status"] == "failed"
    assert "private" not in json.dumps(results)
    assert results["playwright:phone::a.spec.ts::read"]["draft_ms"] == 17
    scenario = ("R", "S")
    links = {
        scenario: [
            "pytest:tests/test_a.py::TestAPI::test_a[1]",
            "vitest:src/a.ts::panel opens",
            "playwright:phone::a.spec.ts::read",
        ],
        ("R", "Old"): [],
    }
    data = sr.report(list(links), links, results, "revision")
    assert data["ok"] and data["counts"] == {"passed": 1, "uncovered": 1}
    assert len(data["scenarios"][0]["tests"]) == 3
    for test in ["test_b", "test_c", "renamed"]:
        broken = links | {
            scenario: links[scenario] + [f"pytest:tests/test_a.py::{test}"]
        }
        assert not sr.report(list(links), broken, results, "")["ok"]
    assert not sr.report(list(links), {}, results, "")["ok"]
    assert not sr.report([scenario], links, results, "")["ok"]


def test_cli_regressions(tmp_path, monkeypatch, capsys):
    spec = tmp_path / "spec.md"
    spec.write_text("### Requirement: Owner\n#### Scenario: Export")
    mapping = tmp_path / "mapping.json"
    mapping.write_text(
        '{"Owner":{"Export":["pytest:tests/test_a.py::test_export",'
        '"vitest:src/a.test.tsx::Owner exports"]}}'
    )
    monkeypatch.setattr(sr, "SPEC", spec)
    monkeypatch.setattr(sr, "MAPPING", mapping)
    assert sr.main(["--pytest-ids"]) == 0
    assert capsys.readouterr().out.strip() == "tests/test_a.py::test_export"
    assert sr.main(["--vitest-files"]) == 0
    assert capsys.readouterr().out.strip() == "src/a.test.tsx"
    xml = tmp_path / "pytest.xml"
    case = '<testcase classname="tests.test_a" name="test_export"/>'
    xml.write_text(case)
    (tmp_path / "vitest.json").write_text(
        '{"testResults":[{"name":"/work/apps/web/src/a.test.tsx","assertionResults":'
        '[{"fullName":"Owner exports","status":"passed"}]}]}'
    )
    assert sr.main([str(tmp_path)]) == 0
    xml.write_text(case.replace("test_export", "renamed"))
    assert sr.main([str(tmp_path)]) == 1
    assert "unresolved · Export" in capsys.readouterr().out
    mapping.write_text("{}")
    assert sr.main([str(tmp_path)]) == 1
    assert "missing mapping · Export" in capsys.readouterr().out


def test_shared_check_counted_once():
    test = "playwright:desktop::letter.spec.ts::read"
    links = {("R", "First"): [test], ("R", "Second"): [test]}
    results = {test: {"status": "passed", "draft_ms": 3348, "log": "sensitive"}}
    page = sr.render_html(sr.report(list(links), links, results, "abc"))
    assert page.count(test) == 2
    assert page.count("3.348 s") == 1
    assert "1 / 1</strong>Linked tests passed" in page
    assert "sensitive" not in page


def test_incomplete_evidence():
    hostile = '</summary><script>alert("x")</script>'
    links = {(hostile, s): [s] for s in ("failed", "skipped", "unresolved")}
    links["R", "Historical"] = []
    headings = [*links, ("R", hostile)]
    links["Old", hostile] = ["retired"]
    results = {s: {"status": s} for s in ("failed", "skipped")}
    page = sr.render_html(sr.report(headings, links, results, "abc"))
    assert "Checks need attention" in page
    for status in ("failed", "skipped", "unresolved", "missing mapping", "uncovered"):
        assert f">{status}</span>" in page
    assert "Stale mapping" in page and "Unavailable" in page
    assert "<script" not in page and "&lt;script&gt;" in page
    assert "default-src 'none'" in page
