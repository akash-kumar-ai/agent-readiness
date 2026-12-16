"""Render scan results (as dicts) to terminal text, Markdown, HTML and JSON."""
from __future__ import annotations

import json
from html import escape

from .models import LAYER_DESCRIPTIONS, LAYERS

DISCLAIMER = ("This report reads public pages only and never purchases anything. Scores are heuristics about "
              "machine-readability; they do not guarantee visibility or ranking in any AI assistant.")


def _commerce_label(d: dict) -> str:
    """yes / no / uncertain; older saved reports only carry is_commerce."""
    st = d.get("commerce_status") or ("yes" if d.get("is_commerce") else "no")
    return "uncertain (treated as no)" if st == "uncertain" else st


def _score(s) -> str:
    return "—" if s is None else str(s)


def bar(score, width: int = 20) -> str:
    if score is None:
        return "·" * width
    n = round(score / 100 * width)
    return "█" * n + "░" * (width - n)


# ---------------------------------------------------------------- terminal
def to_text(d: dict, plan_limit: int = 5) -> str:
    lines = [f"Agent readiness: {d['final_url']}",
             f"Overall: {_score(d['overall'])}/100  ({d['overall_status']})"]
    if not d["reachable"]:
        lines.append(f"  {d['error']}")
        return "\n".join(lines)
    lines.append(f"Platform: {d['platform']} · commerce: {_commerce_label(d)} · "
                 f"{len(d['pages_sampled'])} pages sampled · {d['requests_made']} requests · {d['duration_s']}s")
    lines.append("")
    for l in d["layers"]:
        lines.append(f"  {l['name']:<24} {bar(l['score'])} {_score(l['score']):>3}  {l['status']:<15} "
                     f"{l['issues']} issue(s)")
    if d["action_plan"]:
        lines += ["", f"Top fixes (of {len(d['action_plan'])}):"]
        for a in d["action_plan"][:plan_limit]:
            lines.append(f"  {a['rank']}. [{a['severity']}] {a['title']} - {a['finding']}")
    lines += ["", DISCLAIMER]
    return "\n".join(lines)


# ---------------------------------------------------------------- markdown
def to_markdown(d: dict) -> str:
    out = [f"# Agent readiness report: {d['final_url']}", "",
           f"**Overall score: {_score(d['overall'])}/100** ({d['overall_status']})  ",
           f"Scanned {d['scanned_at']} · platform: {d['platform']} · commerce site: "
           f"{_commerce_label(d)} · {len(d['pages_sampled'])} pages sampled · "
           f"agent-readiness {d['tool_version']}", ""]
    if not d["reachable"]:
        out += [f"> Could not reach the site: {d['error']}", ""]
        return "\n".join(out)
    out += ["## Layers", "", "| Layer | Score | Status | Issues |", "|---|---:|---|---:|"]
    for l in d["layers"]:
        out.append(f"| {l['name']} | {_score(l['score'])} | {l['status']} | {l['issues']} |")
    out += ["", "## Action plan (highest priority first)", ""]
    if not d["action_plan"]:
        out.append("No issues found. 🎉")
    for a in d["action_plan"]:
        out += [f"### {a['rank']}. {a['title']}",
                f"*{a['layer_name']} · severity {a['severity']} · priority {a['priority']}*", "",
                f"**Finding:** {a['finding']}", ""]
        if a["evidence"]:
            out += ["**Evidence:**", ""] + [f"- {e}" for e in a["evidence"]] + [""]
        out += [f"**How to fix:** {a['guidance']}", "", "<details><summary>Copy-paste prompt for your AI assistant or developer</summary>", "",
                "```text", a["prompt"], "```", "", "</details>", ""]
    out += ["## All findings", ""]
    for l in d["layers"]:
        out += [f"### {l['name']} — {_score(l['score'])} ({l['status']})", f"_{LAYER_DESCRIPTIONS[l['key']]}_", ""]
        if l.get("note"):
            out.append(f"> {l['note']}")
        for f in l["findings"]:
            icon = {"pass": "✅", "partial": "🟡", "fail": "❌", "n/a": "➖", "unknown": "❔"}[f["status"]]
            text = f["summary"] or f["na_reason"]
            out.append(f"- {icon} **{f['title']}** — {text}")
            for e in f["evidence"][:8]:
                out.append(f"  - {e}")
        out.append("")
    out += ["## Pages sampled", ""] + [f"- {u}" for u in d["pages_sampled"]] + ["", f"_{DISCLAIMER}_", ""]
    return "\n".join(out)


# ---------------------------------------------------------------- html
CSS = """
*{box-sizing:border-box}body{font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;
background:#f6f7f9;color:#1b1f24}main{max-width:960px;margin:0 auto;padding:24px}
h1{font-size:22px;margin:0 0 4px}h2{margin-top:32px}.muted{color:#5b6470;font-size:13px}
.hero{display:flex;gap:24px;align-items:center;background:#fff;border-radius:14px;padding:20px;
box-shadow:0 1px 3px #0001}.score{font-size:56px;font-weight:700;min-width:130px;text-align:center}
.score small{font-size:16px;color:#5b6470;display:block;font-weight:500}
.layers{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px;margin-top:16px}
.card{background:#fff;border-radius:12px;padding:14px 16px;box-shadow:0 1px 3px #0001}
.card h3{margin:0;font-size:15px;display:flex;justify-content:space-between}.meter{height:8px;background:#e7e9ee;
border-radius:4px;margin:8px 0;overflow:hidden}.meter i{display:block;height:100%}
.strong{color:#137333}.good{color:#3b7d23}.needs{color:#b26a00}.weak{color:#c5221f}.na{color:#5b6470}
.action{background:#fff;border-radius:12px;padding:16px;margin:12px 0;box-shadow:0 1px 3px #0001}
.tag{display:inline-block;font-size:12px;padding:1px 8px;border-radius:10px;background:#eef1f5;margin-right:6px}
.tag.high{background:#fde8e7;color:#a50e0e}.tag.medium{background:#fef3e0;color:#8a5300}.tag.low{background:#e8f0fe;color:#1a56b8}
pre{white-space:pre-wrap;background:#0f1720;color:#e6edf3;padding:12px;border-radius:8px;font-size:13px}
details{margin-top:8px}summary{cursor:pointer;font-weight:600}ul.ev{margin:6px 0;padding-left:20px;font-size:13px;color:#333}
table{border-collapse:collapse;width:100%;background:#fff}td,th{padding:6px 10px;border-bottom:1px solid #e7e9ee;text-align:left;font-size:14px}
button.copy{float:right;font-size:12px;cursor:pointer}
"""

COPY_JS = """<script>document.querySelectorAll('button.copy').forEach(b=>b.onclick=()=>{
navigator.clipboard.writeText(b.nextElementSibling.innerText);b.textContent='Copied';setTimeout(()=>b.textContent='Copy',1500)});</script>"""


def _cls(status: str) -> str:
    return {"strong": "strong", "good": "good", "needs work": "needs", "weak": "weak"}.get(status, "na")


def _color(score) -> str:
    if score is None:
        return "#b0b6be"
    return "#1e8e3e" if score >= 80 else "#5ea323" if score >= 60 else "#e08e0b" if score >= 40 else "#d93025"


def to_html_fragment(d: dict) -> str:
    e = escape
    h = [f"<div class='hero'><div class='score {_cls(d['overall_status'])}'>{_score(d['overall'])}"
         f"<small>/100 · {e(d['overall_status'])}</small></div><div><h1>{e(d['final_url'])}</h1>"
         f"<div class='muted'>Scanned {e(d['scanned_at'])} · platform: {e(d['platform'])} · commerce site: "
         f"{_commerce_label(d)} · {len(d['pages_sampled'])} pages sampled · "
         f"{d['requests_made']} requests</div></div></div>"]
    if not d["reachable"]:
        h.append(f"<p class='weak'>Could not reach the site: {e(d['error'])}</p>")
        return "".join(h)
    h.append("<div class='layers'>")
    for l in d["layers"]:
        w = 0 if l["score"] is None else l["score"]
        h.append(f"<div class='card'><h3>{e(l['name'])}<span class='{_cls(l['status'])}'>{_score(l['score'])}</span></h3>"
                 f"<div class='meter'><i style='width:{w}%;background:{_color(l['score'])}'></i></div>"
                 f"<div class='muted'>{e(l['status'])} · {l['issues']} issue(s)<br>{e(LAYER_DESCRIPTIONS[l['key']])}</div></div>")
    h.append("</div><h2>Action plan</h2>")
    if not d["action_plan"]:
        h.append("<p>No issues found.</p>")
    for a in d["action_plan"]:
        ev = "".join(f"<li>{e(x)}</li>" for x in a["evidence"])
        h.append(f"<div class='action'><div><span class='tag {e(a['severity'])}'>{e(a['severity'])}</span>"
                 f"<span class='tag'>{e(a['layer_name'])}</span><span class='muted'>priority {a['priority']}</span></div>"
                 f"<h3 style='margin:8px 0 4px'>{a['rank']}. {e(a['title'])}</h3><p style='margin:4px 0'>{e(a['finding'])}</p>"
                 + (f"<ul class='ev'>{ev}</ul>" if ev else "") +
                 f"<p><b>How to fix:</b> {e(a['guidance'])}</p><details><summary>Copy-paste prompt for your AI "
                 f"assistant or developer</summary><button class='copy'>Copy</button><pre>{e(a['prompt'])}</pre></details></div>")
    h.append("<h2>All findings</h2>")
    for l in d["layers"]:
        h.append(f"<details><summary>{e(l['name'])} — {_score(l['score'])} ({e(l['status'])})</summary><table>")
        for f in l["findings"]:
            ev = "".join(f"<li>{e(x)}</li>" for x in f["evidence"][:8])
            h.append(f"<tr><td style='width:70px'>{e(f['status'])}</td><td><b>{e(f['title'])}</b><br>"
                     f"{e(f['summary'] or f['na_reason'])}" + (f"<ul class='ev'>{ev}</ul>" if ev else "") + "</td></tr>")
        h.append("</table></details>")
    pages = "".join(f"<li>{e(u)}</li>" for u in d["pages_sampled"])
    h.append(f"<details><summary>Pages sampled</summary><ul class='ev'>{pages}</ul></details>"
             f"<p class='muted'>{e(DISCLAIMER)}</p>")
    return "".join(h)


def page_shell(title: str, body: str) -> str:
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
            f"content='width=device-width,initial-scale=1'><title>{escape(title)}</title><style>{CSS}</style>"
            f"</head><body><main>{body}</main>{COPY_JS}</body></html>")


def to_html(d: dict) -> str:
    return page_shell(f"Agent readiness: {d['final_url']}", to_html_fragment(d))


def to_json(d: dict) -> str:
    return json.dumps(d, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------- compare
def compare_rows(results: list[dict]) -> tuple[list[str], list[list[str]]]:
    header = ["Site", "Overall"] + [n for _, n, _, _ in LAYERS]
    rows = []
    for i, d in enumerate(results):
        name = d["final_url"] + (" (you)" if i == 0 else "")
        row = [name, _score(d["overall"])]
        for k, _, _, _ in LAYERS:
            l = next((x for x in d["layers"] if x["key"] == k), None)
            row.append(_score(l["score"]) if l and l["score"] is not None else
                       ({"not applicable": "n/a", "could not reach": "no reach"}.get(l["status"], l["status"]) if l else "—"))
        rows.append(row)
    return header, rows


def compare_text(results: list[dict]) -> str:
    header, rows = compare_rows(results)
    short = ["Site", "All", "Feed", "Schema", "Discov", "Access", "Content", "Checkout"]
    widths = [max(len(short[0]), *(len(r[0]) for r in rows))] + [8] * (len(short) - 1)
    fmt = lambda r: "  ".join(str(c)[:w].ljust(w) for c, w in zip(r, widths))
    out = [fmt(short), fmt(["-" * w for w in widths])] + [fmt(r) for r in rows]
    return "\n".join(out)


def compare_markdown(results: list[dict]) -> str:
    header, rows = compare_rows(results)
    out = ["# Agent readiness comparison", "", "| " + " | ".join(header) + " |",
           "|" + "---|" * len(header)]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    out += ["", f"_{DISCLAIMER}_"]
    return "\n".join(out)


def compare_html(results: list[dict]) -> str:
    header, rows = compare_rows(results)
    t = "<h1>Agent readiness comparison</h1><table><tr>" + "".join(f"<th>{escape(h)}</th>" for h in header) + "</tr>"
    for r in rows:
        t += "<tr>" + "".join(f"<td>{escape(c)}</td>" for c in r) + "</tr>"
    t += f"</table><p class='muted'>{escape(DISCLAIMER)}</p>"
    for d in results:
        t += "<hr style='margin:32px 0'>" + to_html_fragment(d)
    return page_shell("Agent readiness comparison", t)
