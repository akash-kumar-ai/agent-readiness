"""Scan history in ~/.agent-readiness/ and diffs between scans (improved / slipped / fixes rechecked)."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse

MAX_HISTORY = 52  # about a year of weekly scans


def home_dir() -> Path:
    return Path(os.environ.get("AGENT_READINESS_HOME") or Path.home() / ".agent-readiness")


def site_key(url: str) -> str:
    host = urlparse(url if "://" in url else "https://" + url).netloc.lower().removeprefix("www.")
    return re.sub(r"[^a-z0-9.-]", "_", host) or "site"


def history_path(url: str) -> Path:
    return home_dir() / "history" / f"{site_key(url)}.json"


def compact(d: dict) -> dict:
    """What we keep per scan: scores and per-finding status, no prompts."""
    return {
        "scanned_at": d["scanned_at"], "url": d["final_url"], "overall": d["overall"],
        "reachable": d["reachable"],
        "layers": {l["key"]: l["score"] for l in d["layers"]},
        "findings": {f["id"]: {"status": f["status"], "score": f["score"], "title": f["title"],
                               "summary": f["summary"]}
                     for l in d["layers"] for f in l["findings"]},
    }


def load(url: str) -> list[dict]:
    p = history_path(url)
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text())
    except ValueError:
        return []


def save(url: str, d: dict) -> Path:
    p = history_path(url)
    p.parent.mkdir(parents=True, exist_ok=True)
    hist = load(url) + [compact(d)]
    p.write_text(json.dumps(hist[-MAX_HISTORY:], indent=1))
    (p.parent.parent / "latest").mkdir(exist_ok=True)
    (p.parent.parent / "latest" / f"{site_key(url)}.json").write_text(json.dumps(d, indent=1))
    return p


def diff(prev: dict, cur: dict) -> dict:
    """Compare two compact scans."""
    out = {"previous_scan": prev["scanned_at"], "current_scan": cur["scanned_at"],
           "overall": {"before": prev["overall"], "after": cur["overall"]},
           "layers": [], "fixed": [], "still_open": [], "regressed": [], "improved": [], "slipped": []}
    for k, after in cur["layers"].items():
        before = prev["layers"].get(k)
        out["layers"].append({"layer": k, "before": before, "after": after,
                              "delta": None if before is None or after is None else after - before})
    pf, cf = prev["findings"], cur["findings"]
    for fid, c in cf.items():
        p = pf.get(fid)
        if not p or p["score"] is None or c["score"] is None:
            continue
        was_issue = p["status"] in ("fail", "partial")
        is_issue = c["status"] in ("fail", "partial")
        entry = {"id": fid, "title": c["title"], "before": p["status"], "after": c["status"], "now": c["summary"]}
        if was_issue and not is_issue:
            out["fixed"].append(entry)
        elif was_issue and is_issue:
            out["still_open"].append(entry)
            if c["score"] > p["score"] + 1e-6:
                out["improved"].append(entry)
            elif c["score"] < p["score"] - 1e-6:
                out["slipped"].append(entry)
        elif not was_issue and is_issue:
            out["regressed"].append(entry)
    b, a = prev["overall"], cur["overall"]
    out["has_regression"] = bool(out["regressed"] or out["slipped"] or (b is not None and a is not None and a < b)
                                 or (prev.get("reachable") and not cur.get("reachable")))
    return out


def diff_text(dd: dict) -> str:
    b, a = dd["overall"]["before"], dd["overall"]["after"]
    delta = "" if b is None or a is None else f" ({a - b:+d})"
    lines = [f"Since last scan ({dd['previous_scan']}): overall {b} -> {a}{delta}"]
    for l in dd["layers"]:
        if l["delta"]:
            lines.append(f"  {l['layer']:<11} {l['before']} -> {l['after']} ({l['delta']:+d})")
    for label, key in (("Fixed (recheck passed)", "fixed"), ("Regressed (was passing)", "regressed"),
                       ("Slipped", "slipped"), ("Improved but still open", "improved")):
        if dd[key]:
            lines.append(f"{label}:")
            lines += [f"  - {e['title']}: {e['before']} -> {e['after']}" for e in dd[key]]
    lines.append(f"Still open: {len(dd['still_open'])} issue(s).")
    return "\n".join(lines)


def diff_markdown(dd: dict, url: str) -> str:
    out = [f"## Agent readiness changes for {url}", "", "```", diff_text(dd), "```"]
    return "\n".join(out)
