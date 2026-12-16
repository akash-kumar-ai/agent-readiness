"""Layer 4 - Programmatic access."""
from __future__ import annotations

import re
import statistics

from ..models import Finding

CHALLENGE_RE = re.compile(
    r"(just a moment\.\.\.|cf-chl|challenge-platform|attention required|captcha|access denied|"
    r"request unsuccessful|incapsula|perimeterx|px-captcha|datadome|are you a robot|bot detection)", re.I)


def looks_blocked(resp) -> bool:
    if resp.status in (401, 403, 406, 429, 503):
        return True
    return bool(resp.ok and len(resp.text) < 40000 and CHALLENGE_RE.search(resp.text[:40000]))


def run(ctx) -> list[Finding]:
    from . import page_list
    L = "access"
    out: list[Finding] = []
    home = ctx.home
    r = home.response

    out.append(Finding("access.http_status", L, "Homepage answers with HTTP 200", weight=2, severity="high",
                       score=1.0 if r.ok and not looks_blocked(r) else 0.0,
                       summary=f"HTTP {r.status} in {r.elapsed:.2f}s" +
                               (f", redirected to {r.final_url}" if r.final_url and r.final_url.rstrip('/') != r.url.rstrip('/') else "") +
                               (" - looks like a bot challenge page." if looks_blocked(r) else ""),
                       guidance="Serve the homepage with a 200 status to ordinary HTTP clients, without "
                                "interstitials or challenge pages."))

    # Bot UA comparison
    f = Finding("access.bot_ua", L, "AI-agent user agents get the same page as browsers", weight=3, severity="high",
                guidance="Check your CDN/WAF bot rules (Cloudflare, Akamai, Fastly, DataDome...). Allow verified AI "
                         "assistant agents such as ChatGPT-User, OAI-SearchBot, Claude-User and PerplexityBot, or "
                         "rate-limit them instead of blocking.")
    browser = ctx.ua_tests.get("browser")
    if browser is None or browser.network_error:
        f.unknown, f.na_reason = True, "Comparison requests failed."
    else:
        rows, blocked = [], []
        base_len = len(browser.text)
        rows.append(f"Browser UA: HTTP {browser.status}, {base_len} bytes"
                    + (" (challenge/blocked)" if looks_blocked(browser) else ""))
        for name, resp in ctx.ua_tests.items():
            if name == "browser":
                continue
            ratio = (len(resp.text) / base_len) if base_len else 0
            is_blocked = looks_blocked(resp) and not looks_blocked(browser)
            much_smaller = resp.ok and base_len > 5000 and ratio < 0.3
            if is_blocked or much_smaller or (resp.network_error and not browser.network_error):
                blocked.append(name)
            rows.append(f"{name} UA: HTTP {resp.status or resp.error}, {len(resp.text)} bytes"
                        + (f" ({ratio:.0%} of browser)" if base_len else "")
                        + (" (challenge/blocked)" if looks_blocked(resp) else ""))
        agents = [k for k in ctx.ua_tests if k != "browser"]
        if looks_blocked(browser) and all(looks_blocked(ctx.ua_tests[a]) for a in agents):
            f.score = 0.0
            f.summary = "Every automated client is challenged or blocked, including the browser-style request."
        else:
            f.score = 1 - len(blocked) / max(1, len(agents))
            f.summary = (f"Served differently / blocked for: {', '.join(blocked)}." if blocked
                         else "AI-agent user agents received an equivalent page.")
        f.evidence = rows
    out.append(f)

    # Content without JavaScript
    pages = ctx.all_pages
    thin = [p for p in pages if p.js_dependent]
    ratios = []
    for p in pages:
        if p.html:
            ratios.append(len(p.text) / max(1, len(p.html)))
    out.append(Finding("access.no_js", L, "Content is readable without running JavaScript", weight=3, severity="high",
                       score=1 - len(thin) / len(pages),
                       summary=f"{len(pages) - len(thin)} of {len(pages)} pages deliver their text in raw HTML without needing JavaScript "
                               f"(median text/HTML ratio {statistics.median(ratios) if ratios else 0:.1%}).",
                       evidence=[f"{p.url}: {p.word_count} words in raw HTML"
                                 + (" (empty JS app root)" if p.js_root_empty else "")
                                 + (" (noscript asks for JavaScript)" if p.needs_js_notice else "")
                                 + f", scripts are {p.script_bytes / max(1, len(p.html)):.0%} of HTML" for p in thin[:5]],
                       guidance="Most AI agents do not run JavaScript. Use server-side rendering or static generation "
                                "so product names, prices, descriptions and policies are in the initial HTML."))

    # Response times
    times = [p.response.elapsed for p in pages if p.response.status]
    med = statistics.median(times) if times else None
    if med is not None:
        sc = 1.0 if med <= 1.5 else (0.5 if med <= 3.5 else 0.0)
        slow = [p for p in pages if p.response.elapsed > 3.5]
        out.append(Finding("access.speed", L, "Pages respond quickly", weight=1, severity="low", score=sc,
                           summary=f"Median response {med:.2f}s across {len(times)} pages (max {max(times):.2f}s).",
                           evidence=[f"{p.url}: {p.response.elapsed:.2f}s" for p in slow[:5]],
                           guidance="Agents use short timeouts. Cache HTML at the edge and aim for under 1.5s to first "
                                    "full response."))

    # Sampled pages fetched OK
    sampled = ctx.pages
    if sampled:
        bad = [p for p in sampled if not p.ok]
        out.append(Finding("access.page_status", L, "Sampled pages return HTTP 200", weight=1, severity="medium",
                           score=1 - len(bad) / len(sampled),
                           summary=f"{len(sampled) - len(bad)} of {len(sampled)} sampled pages returned 200.",
                           evidence=[f"{p.url}: HTTP {p.response.status or p.response.error}" for p in bad[:5]],
                           guidance="Fix broken or blocked URLs listed in your sitemap and internal links."))

    # Public JSON API
    apis = []
    if ctx.probe("/products.json?limit=5").json() is not None:
        apis.append("/products.json (Shopify catalogue)")
    if isinstance(ctx.probe("/wp-json/wc/store/products?per_page=5").json(), list):
        apis.append("/wp-json/wc/store/products (WooCommerce Store API)")
    for path in ("/openapi.json", "/swagger.json", "/api-docs"):
        d = ctx.probe(path).json()
        if isinstance(d, dict) and ("openapi" in d or "swagger" in d or "paths" in d):
            apis.append(f"{path} (OpenAPI document)")
    blob = " ".join(p.html[:400000] for p in pages)
    if re.search(r"/api/2\d{3}-\d{2}/graphql\.json|storefront[-_ ]?access[-_ ]?token", blob, re.I):
        apis.append("Shopify Storefront GraphQL hints in page source")
    elif re.search(r"[\"'](/[\w/-]*graphql)[\"']", blob):
        apis.append("GraphQL endpoint referenced in page source")
    out.append(Finding("access.public_api", L, "A public, documented read API exists",
                       weight=2 if ctx.is_commerce else 1, severity="medium" if ctx.is_commerce else "low",
                       score=1.0 if apis else 0.0,
                       summary=("Found: " + "; ".join(apis)) if apis else
                               "No public catalogue API, OpenAPI document or GraphQL endpoint found.",
                       evidence=apis,
                       guidance="Expose a read-only, rate-limited API for catalogue data (or keep your platform's "
                                "built-in one enabled) and document it with OpenAPI so agents can query products "
                                "directly."))

    # MCP advertised
    mcp = []
    for path in ("/.well-known/mcp.json", "/.well-known/mcp"):
        if ctx.probe(path).json() is not None:
            mcp.append(path)
    if re.search(r"model context protocol|/mcp[\"'/]|mcp server", blob, re.I):
        mcp.append("MCP mentioned in page source")
    out.append(Finding("access.mcp", L, "An MCP server is advertised for agents", weight=1, severity="low",
                       score=1.0 if mcp else 0.0,
                       summary=("Found: " + ", ".join(mcp)) if mcp else "No MCP server advertised.",
                       guidance="Optional and emerging: if your platform offers an MCP server (Shopify's Storefront "
                                "MCP, for example) or you build one, advertise it at /.well-known/ and in llms.txt."))
    return out
