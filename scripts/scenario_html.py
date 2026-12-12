"""Offline view of the sanitized story-capture evidence, with no runner logs."""

from html import escape

STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#f6f6f1;color:#1c3032;font:16px/1.5 system-ui,sans-serif;overflow-wrap:anywhere}
main{max-width:940px;padding:28px 24px 64px;margin:auto}
header,nav,.row{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
header{padding-bottom:18px;border-bottom:1px solid #c8d2cb;font-size:14px}
i{display:inline-block;width:14px;height:14px;background:#05665f;box-shadow:5px 5px #e9b055;margin-right:14px;border-radius:2px}
h1,h2{font:normal 46px/1.1 Georgia,serif;letter-spacing:-.03em;margin:26px 0 14px}
h2{font-size:29px;margin-top:32px}h3{font-size:16px;margin:24px 0 8px}
.panel{background:#143e3e;color:white;border-radius:16px;padding:26px 28px;margin:8px 0 18px}
strong{display:block;font:600 25px/1.35 system-ui;font-variant-numeric:tabular-nums}
.panel strong{font-size:34px}.panel p{color:#dcece7;margin:6px 0 0}
progress{width:100%;height:9px;appearance:none;border:0;margin-top:20px;accent-color:#76dfbf}
progress::-webkit-progress-bar{background:#557276;border-radius:6px}
progress::-webkit-progress-value{background:#76dfbf;border-radius:6px}
.pass{color:#006857}.gap{color:#884900}.issue{color:#a12521}
span{font-weight:650;font-size:13px;text-transform:capitalize}
summary span{display:inline-block;min-width:98px;margin-right:8px}
a{color:#005b58;text-underline-offset:4px}
nav{justify-content:flex-start;gap:6px 18px;font-size:14px}
details{background:white;border:1px solid #d9e1d9;border-radius:8px;margin-bottom:6px;scroll-margin-top:16px}
details:target,:focus-visible{outline:2px solid #945708}details p{font-size:14px;padding:0 20px;margin:0 0 16px}
summary{cursor:pointer;padding:14px 16px}summary:hover{background:#edf4ef}
section{display:grid;grid-template-columns:1fr 1fr;gap:12px}
section div{border-top:2px solid #22726b;padding:14px 0 0}
small,footer{color:#475d5f}footer{border-top:1px solid #cad6cf;margin-top:28px;padding:18px 0;font-size:13px}
@media(max-width:550px){
 main{padding:18px 16px}h1{font-size:36px}.panel{padding:18px}.panel strong{font-size:26px}
 .panel .row{display:grid;grid-template-columns:1fr 1fr}.panel p,section{font-size:14px}
 summary span{min-width:80px}summary{font-size:14px;padding:12px}
}
"""


def badge(status):
    tone = {"passed": "pass", "uncovered": "gap"}.get(status, "issue")
    return f'<span class="{tone}">{escape(status)}</span>'


def timings(tests):
    for project, label in (
        ("desktop", "Desktop · 1440 px"),
        ("phone", "Phone · 390 px"),
    ):
        ms = next(
            (
                v.get("draft_ms")
                for k, v in tests.items()
                if k.startswith(f"playwright:{project}::")
            ),
            None,
        )
        value = f"{ms / 1000:.3f} s" if type(ms) is int and ms > 0 else "Unavailable"
        yield f"<div>{label}<strong>{value}</strong></div>"


def render_html(data):
    rows = data["scenarios"]
    total = len(rows)
    passed = data["counts"].get("passed", 0)
    gaps = data["counts"].get("uncovered", 0)
    tests = {k: v for row in rows for k, v in row["tests"].items()}
    successful = sum(t["status"] == "passed" for t in tests.values())
    verdict = "Required checks passed" if data["ok"] else "Checks need attention"
    tone = "pass" if data["ok"] else "issue"
    revision = escape(data["revision"])
    title = escape(data["capability"].replace("-", " ").capitalize())
    body, issues, uncovered = [], [], []
    last = None
    for i, row in enumerate(rows):
        if row["requirement"] != last:
            last = row["requirement"]
            body.append(f"<h3>{escape(last)}</h3>")
        status = row["status"]
        name = escape(row["scenario"])
        if status != "passed":
            links = uncovered if status == "uncovered" else issues
            links.append(f'<a href="#s{i}">{name}</a>')
        opened = " open" if status != "passed" else ""
        body.append(
            f'<details id="s{i}"{opened}><summary>{badge(status)}{name}</summary>'
        )
        for key, test in row["tests"].items():
            body.append(f"<p>{badge(test['status'])} <code>{escape(key)}</code></p>")
        if not row["tests"]:
            message = (
                "Historical gap. No test linked."
                if status == "uncovered"
                else "Missing test mapping."
            )
            body.append(f"<p>{message}</p>")
        body.append("</details>")
    for requirement, scenario in data["stale"]:
        issues.append(f"Stale mapping · {escape(requirement)} / {escape(scenario)}")
    blockers = (
        f'<h3 class="issue">Blocking issues</h3><nav>{" ".join(issues)}</nav>'
        if issues
        else ""
    )
    advisory = (
        f'<h3 class="gap">Historical gaps · advisory</h3><nav>{" ".join(uncovered)}</nav>'
        if uncovered
        else ""
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none';form-action 'none'">
<title>{title} · Mosaic Life · {revision[:12]}</title><style>{STYLE}</style></head>
<body><main><header><div><i></i><b>Mosaic Life</b> &nbsp; / &nbsp; Scenario report</div><code>{revision[:12]}</code></header>
<div class="row"><h1>{title}</h1><b class="{tone}">{verdict}</b></div>
<div class="panel"><div class="row">
<div><strong>{passed} / {total}</strong>Scenarios passed</div>
<div><strong>{total - passed - gaps}</strong>Need review</div>
<div><strong>{gaps}</strong>Uncovered</div>
<div><strong>{successful} / {len(tests)}</strong>Linked tests passed</div></div>
<progress aria-label="Scenarios passed" value="{passed}" max="{total}"></progress>
<p>{passed / total:.1%} of scenarios passed. Shared tests count once in the summary.</p></div>
{blockers}{advisory}
<h2>Time to editable draft</h2><section>{"".join(timings(tests))}</section>
<p><small>From submitting three pages to seeing the expected text in the editor with a fake vision provider.
Individual processing times were not collected.</small></p>
<h2>Scenario results</h2><p>Expand a scenario to inspect its linked tests and outcomes.</p>
{"".join(body)}
<footer>Tested revision &nbsp; <code>{revision}</code></footer></main></body></html>
"""
