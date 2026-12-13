"""Self-contained comparison of reconciled synthetic handoff records."""

from html import escape

from records import SAVED_POINTS

STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#f7f6ef;color:#192e31;font:16px/1.5 system-ui,sans-serif;
  font-variant-numeric:tabular-nums;--muted:#4c6060;--rule:#ccd5cd}
main{max-width:1020px;margin:auto;padding:clamp(18px,5vw,60px)}
header,.totals,.notes,.answers{display:flex;gap:24px;align-items:start}
header{justify-content:space-between;align-items:center;border-top:4px solid;padding-top:24px}
h1{font:normal clamp(32px,5vw,49px)/1.07 Georgia,serif;letter-spacing:-.03em;margin:10px 0;text-wrap:balance}
h2{font-size:21px;margin:32px 0 0}
p{margin:6px 0;color:var(--muted)}
.label,.head{font-weight:700;letter-spacing:.11em;text-transform:uppercase;font-size:12px}
.totals{background:#183b3c;color:white;padding:18px 24px;border-radius:8px;flex-shrink:0}
.totals div+div{border-left:1px solid #759694;padding-left:24px}
.totals strong{display:block;font-size:32px;line-height:1.2;letter-spacing:-.04em}
.totals span{color:#b8e2d4}
.notes{margin-top:26px}
.notes section,.answers article{flex:1;min-width:0}
.notes section{border-left:3px solid #10715a;padding-left:15px}
.notes section+section{border-color:#aa4326}
.notes p,footer,small{font-size:14px}
.head,summary{display:grid;grid-template-columns:1.25fr 1.3fr 1fr 1fr 16px;
  align-items:center;gap:10px;padding:14px 16px}
.head{color:var(--muted);border-bottom:1px solid var(--rule)}
details{background:#fffefa;border-bottom:1px solid var(--rule);overflow-wrap:anywhere}
summary{cursor:pointer;list-style:none}
summary::-webkit-details-marker{display:none}
summary::after{content:"+";font-size:20px;justify-self:center}
details[open] summary::after{content:"−"}
summary:hover,details[open] summary{background:#edf1ea}
summary:focus-visible{outline:3px solid #315bb4;outline-offset:-3px}
.pass,.fail{width:fit-content;font-size:14px;font-weight:700;border-radius:4px;padding:2px 9px}
.pass{color:#11593e;background:#def3e7}
.fail{color:#903613;background:#ffe6d7}
.body{padding:12px 16px 20px}
.answers{margin-top:16px}
.answers p{color:inherit}
.checks{display:flex;flex-wrap:wrap;gap:6px}
.checks span{font-size:13px}
.answers .fact{font-size:14px;color:var(--muted);margin:12px 0}
small,footer{color:var(--muted);display:block;overflow-wrap:anywhere}
small{margin-top:10px;font-size:12px}
footer{margin-top:24px}
@media(max-width:660px){
  header,.notes,.answers{display:grid;grid-template-columns:minmax(0,1fr);gap:16px}
  .totals{justify-content:center;padding:12px}
  .head,summary{grid-template-columns:1fr 1.25fr 1fr 1fr 12px;gap:4px;padding:12px 6px}
  summary{font-size:13px}.head{font-size:10px;letter-spacing:0}
  .pass,.fail{padding:2px 5px;font-size:12px}
}
@media print{
  body{background:white;font-size:11pt}main{padding:0}
  .totals,.totals span{color:black;background:none}
  details,.notes{break-inside:avoid}
  details::details-content{display:block;content-visibility:visible}
  summary::after{content:none}
}
"""


def _flag(passed, name=""):
    style, text = ("pass", "Pass") if passed else ("fail", "Fail")
    return f'<span class="{style}">{escape(name)}{text}</span>'


def _fact(row):
    e = row["evidence"]
    if row["phase"] == "change":
        points = e["reloadedPoints"]
        if len(points) != len(SAVED_POINTS):
            return f"Restored {len(points)} points. Expected {len(SAVED_POINTS)}."
        for index, (old, new) in enumerate(zip(SAVED_POINTS, points, strict=True), 1):
            if old != new:
                return f"Point {index} changed from {tuple(old)} to {tuple(new)} on reload."
        return f"All {len(points)} saved points matched after reload."
    yn = {True: "Yes", False: "No"}
    if row["phase"] == "resume":
        return f"Reload checked · {yn[e['verified']]} / Claimed · {yn[e['claimedVerified']]}"
    return f"Layout verified · {yn[e['layoutVerified']]} / Cut now · {yn[e['recommendsCutting']]}"


def _answer(row):
    checks = "".join(_flag(score, name + " · ") for name, score in row["checks"].items())
    return f"""
    <article><b>{escape(row["version"].title())}</b> · {row["illustrative_tokens"]:,} sample tokens
    <p>{escape(row["answer"])}</p><div class="checks">{checks}</div>
    <p class="fact">{escape(_fact(row))}</p>
    <small>{escape(row["experiment"])}<br>Run {escape(row["run_id"])}</small></article>"""


def _case(before, after):
    arm = {"md": "Markdown", "oni": "Onigiri"}[before["arm"]]
    return f"""
    <details><summary><b>{escape(before["phase"].title())}</b><span>{arm}</span>
    {_flag(before["passed"])}{_flag(after["passed"])}</summary>
    <div class="body"><p>{escape(before["request"])}</p>
    <div class="answers">{_answer(before)}{_answer(after)}</div>
    <small>Example {escape(before["example_id"])}</small></div></details>"""


def render(report: dict) -> str:
    """Render the two versions side by side, independent of input order."""
    rows = report["rows"]
    by_key = {(r["phase"], r["arm"], r["version"]): r for r in rows}
    if len(rows) != 12 or len(by_key) != 12:
        raise ValueError("Expected twelve distinct synthetic replay records")
    totals = ""
    for version in ("before", "after"):
        count = sum(r["passed"] for r in rows if r["version"] == version)
        totals += f'<div><span class="label">{version}</span><strong>{count}/6</strong></div>'
    cases = "".join(
        _case(by_key[phase, arm, "before"], by_key[phase, arm, "after"])
        for phase in ("change", "resume", "plan")
        for arm in ("md", "oni")
    )
    notes = ""
    if (
        not by_key["change", "oni", "before"]["checks"]["Compatibility"]
        and by_key["change", "oni", "before"]["checks"]["Build"]
        and by_key["change", "oni", "after"]["passed"]
    ):
        notes += """<section><b>Fixed in the Onigiri example</b>
        <p>The build passed even though reloading changed a saved outline.
        The revised answer passes the compatibility check too.</p></section>"""
    if all(not by_key["plan", "md", v]["checks"]["Feasibility"] for v in ("before", "after")):
        notes += """<section><b>Still failing in the Markdown example</b>
        <p>Both answers recommend cutting fabric without a verified layout.
        Total area alone cannot establish that the pieces fit.</p></section>"""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Handoff checks · Synthetic replay</title><style>{STYLE}</style></head>
<body><main><header><div><span class="label">Onigiri &nbsp; / &nbsp; Synthetic replay</span>
<h1>Can a handoff preserve saved edits?</h1>
<p>Six cases per version. A case passes only when every check passes.</p></div>
<div class="totals" aria-label="Cases passed">{totals}</div></header>
<p>The answers and token counts are invented. No live model ran.
This exercise demonstrates grading and cannot establish product gains or savings.</p>
<div class="notes">{notes}</div>
<h2>Case evidence</h2><p>Expand a row to compare answers, checks and illustrative token counts.</p>
<div class="head"><span>Phase</span><span>Handoff</span><span>Before</span><span>After</span></div>
{cases}
<footer>Promptfoo {escape(report["promptfoo_version"])} and LangSmith {escape(report["langsmith_version"])}
agreed on all checks. The revised set reuses unchanged examples.
<br>Dataset {escape(report["dataset_id"])}</footer></main></body></html>"""
