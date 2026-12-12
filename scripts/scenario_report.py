"""Join the story-capture inventory to one run's results. No raw runner logs leave here."""

import argparse
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from scenario_html import render_html

ROOT = Path(__file__).resolve().parents[1]
CAPABILITY = "story-capture"
MAPPING = ROOT / f"tests/scenarios/{CAPABILITY}.json"
SPEC = ROOT / f"openspec/specs/{CAPABILITY}/spec.md"


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate entry: {key}")
        result[key] = value
    return result


def read_links(path):
    groups = json.loads(path.read_text(), object_pairs_hook=unique)
    links = {}
    for requirement, scenarios in groups.items():
        for name, ids in scenarios.items():
            if isinstance(ids, str) and ids.startswith("Historical gap: "):
                links[requirement, name] = []
                continue
            if not isinstance(ids, list) or not ids or len(ids) != len(set(ids)):
                raise ValueError(f"Invalid or duplicate links: {name}")
            for test in ids:
                if not re.fullmatch(
                    r"(pytest:tests/|playwright:|vitest:src/).+::.+", test
                ):
                    raise ValueError(f"Invalid test ID: {name}")
            links[requirement, name] = ids
    return links


def inventory(text):
    headings = []
    requirement = None
    for line in text.splitlines():
        if line.startswith("### Requirement: "):
            requirement = line.split(": ", 1)[1].strip()
        elif line.startswith("#### Scenario: "):
            name = line.split(": ", 1)[1].strip()
            if not requirement or not name or (requirement, name) in headings:
                raise ValueError(f"Ambiguous scenario: {name}")
            headings.append((requirement, name))
    if not headings:
        raise ValueError("No scenarios found")
    return headings


def playwright_results(suites, parents=()):
    for suite in suites:
        path = (*parents, suite["title"])
        yield from playwright_results(suite.get("suites", []), path)
        for spec in suite.get("specs", []):
            for test in spec["tests"]:
                key = "::".join([test["projectName"], *path, spec["title"]])
                runs = test["results"]
                status = runs[0].get("status") if runs else "skipped"
                result = {"status": "skipped" if status == "skipped" else "failed"}
                annotations = runs[0].get("annotations", []) if runs else []
                for item in test.get("annotations", []) + annotations:
                    if item["type"] == "draft_ms":
                        result["draft_ms"] = int(item["description"])
                if (
                    status == test["expectedStatus"] == "passed"
                    and len(runs) == 1
                    and result.get("draft_ms", 0) > 0
                ):
                    result["status"] = "passed"
                yield f"playwright:{key}", result


def results(directory):
    xml = directory / "pytest.xml"
    if xml.exists():
        for case in ET.parse(xml).iter("testcase"):
            parts = case.get("classname", "").split(".")
            # pytest JUnit uses dotted module paths with an optional Test class.
            cls = "::" + parts.pop() if parts[-1].startswith("Test") else ""
            test = f"pytest:{'/'.join(parts)}.py{cls}::{case.get('name')}"
            status = "skipped" if case.find("skipped") is not None else "passed"
            if case.find("failure") is not None or case.find("error") is not None:
                status = "failed"
            yield test, {"status": status}

    vitest = directory / "vitest.json"
    if vitest.exists():
        for suite in json.loads(vitest.read_text())["testResults"]:
            file = suite["name"].split("/apps/web/")[-1]
            for case in suite["assertionResults"]:
                status = case["status"]
                yield (
                    f"vitest:{file}::{case['fullName']}",
                    {"status": status if status in ("passed", "failed") else "skipped"},
                )

    browser = directory / "playwright.json"
    if browser.exists():
        yield from playwright_results(json.loads(browser.read_text())["suites"])


def report(headings, links, outcomes, revision):
    rows = []
    stale = sorted(links.keys() - set(headings))
    for key in headings:
        tests = {
            t: outcomes.get(t, {"status": "unresolved"}) for t in links.get(key, [])
        }
        statuses = {item["status"] for item in tests.values()}
        if not tests:
            status = "uncovered" if key in links else "missing mapping"
        else:
            status = next(
                s
                for s in ("failed", "unresolved", "skipped", "passed")
                if s in statuses
            )
        rows.append(
            {
                "requirement": key[0],
                "scenario": key[1],
                "status": status,
                "tests": tests,
            }
        )
    counts = Counter(row["status"] for row in rows)
    ok = not stale and not (counts.keys() - {"passed", "uncovered"})
    return {
        "revision": revision,
        "capability": CAPABILITY,
        "ok": ok,
        "counts": counts,
        "stale": stale,
        "scenarios": rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?")
    parser.add_argument("--pytest-ids", action="store_true")
    parser.add_argument("--vitest-files", action="store_true")
    args = parser.parse_args(argv)
    links = read_links(MAPPING)
    if args.pytest_ids:
        ids = {
            t.removeprefix("pytest:")
            for group in links.values()
            for t in group
            if t.startswith("pytest:")
        }
        print(*sorted(ids), sep="\n")
        return 0
    if args.vitest_files:
        files = {
            t.removeprefix("vitest:").split("::", 1)[0]
            for group in links.values()
            for t in group
            if t.startswith("vitest:")
        }
        print(*sorted(files), sep="\n")
        return 0
    if not args.directory:
        parser.error("results directory required")
    revision = args.directory / "revision"
    sha = revision.read_text().strip() if revision.exists() else "unknown"
    if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        sha = "unknown"
    data = report(
        inventory(SPEC.read_text()), links, unique(results(args.directory)), sha
    )
    (args.directory / "report.json").write_text(json.dumps(data, indent=2) + "\n")
    print(f"### {CAPABILITY} · {len(data['scenarios'])} scenarios · {sha[:12]}\n")
    print(", ".join(f"{count} {status}" for status, count in data["counts"].items()))
    for requirement, scenario in data["stale"]:
        print(f"- Stale mapping for {requirement} / {scenario}")
    shown = set()
    for row in data["scenarios"]:
        print(f"- {row['status']} · {row['scenario']}")
        for test, details in row["tests"].items():
            if details["status"] != "passed" or (
                "draft_ms" in details and test not in shown
            ):
                shown.add(test)
                timing = f" ({details['draft_ms']} ms)" if "draft_ms" in details else ""
                print(f"  - {details['status']} · `{test}`{timing}")
    html = args.directory / "report.html"
    html.unlink(missing_ok=True)
    html.write_text(render_html(data), encoding="utf-8")
    return 0 if data["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
