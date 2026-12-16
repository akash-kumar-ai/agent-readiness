"""The six layers of checks. Each module exposes run(ctx) -> list[Finding]."""
from . import access, checkout, content, discovery, feed, structured

LAYER_CHECKS = {
    "feed": feed.run,
    "structured": structured.run,
    "discovery": discovery.run,
    "access": access.run,
    "content": content.run,
    "checkout": checkout.run,
}


def short(url: str, n: int = 90) -> str:
    return url if len(url) <= n else url[: n - 1] + "…"


def page_list(pages, limit: int = 5) -> str:
    urls = [short(p.url if hasattr(p, "url") else p) for p in pages]
    more = f" (+{len(urls) - limit} more)" if len(urls) > limit else ""
    return ", ".join(urls[:limit]) + more
