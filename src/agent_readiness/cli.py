"""Command line interface: scan, compare, rescan, serve."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, history, report
from .fetcher import Fetcher
from .scanner import scan


def _progress(quiet: bool):
    if quiet:
        return None
    return lambda msg: print(f"  … {msg}", file=sys.stderr, flush=True)


def _write_outputs(d: dict, args) -> None:
    for attr, fn in (("json", report.to_json), ("html", report.to_html), ("md", report.to_markdown)):
        path = getattr(args, attr, None)
        if path:
            Path(path).write_text(fn(d), encoding="utf-8")
            print(f"Wrote {path}", file=sys.stderr)


def _fetcher(args) -> Fetcher:
    return Fetcher(timeout=args.timeout)


def _commerce(args):
    return {"auto": None, "yes": True, "no": False}[args.commerce]


def cmd_scan(args) -> int:
    res = scan(args.url, pages=args.pages, fetcher=_fetcher(args), force_commerce=_commerce(args),
               progress=_progress(args.quiet))
    d = res.to_dict()
    print(report.to_text(d, plan_limit=args.top))
    _write_outputs(d, args)
    if args.save:
        history.save(d["final_url"], d)
    return 0 if res.reachable else 2


def cmd_compare(args) -> int:
    sites = [args.url] + args.competitors
    if len(args.competitors) > 10:
        print("compare supports up to 10 competitors", file=sys.stderr)
        return 1
    results = []
    for s in sites:
        print(f"Scanning {s}", file=sys.stderr)
        results.append(scan(s, pages=args.pages, fetcher=_fetcher(args), force_commerce=_commerce(args),
                            progress=_progress(args.quiet)).to_dict())
    print(report.compare_text(results))
    if args.json:
        Path(args.json).write_text(report.to_json({"sites": results}), encoding="utf-8")
    if args.html:
        Path(args.html).write_text(report.compare_html(results), encoding="utf-8")
    if args.md:
        Path(args.md).write_text(report.compare_markdown(results), encoding="utf-8")
    return 0


def cmd_rescan(args) -> int:
    res = scan(args.url, pages=args.pages, fetcher=_fetcher(args), force_commerce=_commerce(args),
               progress=_progress(args.quiet))
    d = res.to_dict()
    prev = history.load(d["final_url"])
    print(report.to_text(d, plan_limit=args.top))
    cur = history.compact(d)
    dd = None
    if prev:
        dd = history.diff(prev[-1], cur)
        print("\n" + history.diff_text(dd))
    else:
        print("\nNo previous scan stored; this scan is the baseline.")
    path = history.save(d["final_url"], d)
    print(f"History: {path}", file=sys.stderr)
    _write_outputs(d, args)
    if args.diff_md and dd:
        Path(args.diff_md).write_text(history.diff_markdown(dd, d["final_url"]) + "\n\n" +
                                      report.to_markdown(d), encoding="utf-8")
    if args.fail_on_regression and dd and dd["has_regression"]:
        return 3
    return 0 if res.reachable else 2


def cmd_serve(args) -> int:
    try:
        from .web import create_app
    except ImportError:
        print("The web UI needs Flask: pip install 'agent-readiness[web]'", file=sys.stderr)
        return 1
    create_app(allow_private=args.allow_private).run(host=args.host, port=args.port, debug=False)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent-readiness",
                                description="Score how easily AI assistants and shopping agents can find, read "
                                            "and buy from a website (public pages only, never purchases).")
    p.add_argument("--version", action="version", version=f"agent-readiness {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, outputs=True):
        sp.add_argument("--pages", type=int, default=10, help="max product/service pages to sample (default 10)")
        sp.add_argument("--timeout", type=float, default=10.0, help="per-request timeout in seconds")
        sp.add_argument("--commerce", choices=["auto", "yes", "no"], default="auto",
                        help="treat the site as a shop (default: auto-detect)")
        sp.add_argument("-q", "--quiet", action="store_true")
        sp.add_argument("--top", type=int, default=5, help="fixes to show in the terminal")
        if outputs:
            sp.add_argument("--json", metavar="FILE")
            sp.add_argument("--html", metavar="FILE")
            sp.add_argument("--md", metavar="FILE")

    s = sub.add_parser("scan", help="scan one site")
    s.add_argument("url")
    s.add_argument("--save", action="store_true", help="also store this scan in history")
    common(s)
    s.set_defaults(func=cmd_scan)

    c = sub.add_parser("compare", help="compare your site with up to 10 competitors")
    c.add_argument("url")
    c.add_argument("competitors", nargs="+")
    common(c)
    c.set_defaults(func=cmd_compare)

    r = sub.add_parser("rescan", help="scan again and show what improved or slipped since last time")
    r.add_argument("url")
    r.add_argument("--fail-on-regression", action="store_true", help="exit code 3 if anything regressed")
    r.add_argument("--diff-md", metavar="FILE", help="write change summary + report as Markdown")
    common(r)
    r.set_defaults(func=cmd_rescan)

    v = sub.add_parser("serve", help="run the local web UI")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8000)
    v.add_argument("--allow-private", action="store_true", help="allow scanning localhost/private IPs")
    v.set_defaults(func=cmd_serve)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
