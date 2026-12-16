"""Orchestrates a scan: fetch, discover pages, run the six layers, score."""
from __future__ import annotations

import re
import time
from urllib.parse import urljoin, urlparse

from . import __version__
from .checks import LAYER_CHECKS
from .context import (PRODUCT_SITEMAP_RE, PROBE_PATHS, Context, detect_platform, parse_sitemap,
                      robots_sitemaps)
from .fetcher import AGENT_UAS, BROWSER_UA, Fetcher
from .models import LAYER_NAMES, LAYER_WEIGHTS, LAYERS, Finding, LayerResult, ScanResult, status_label
from .parse import ASSET_RE, Page, is_product_url, is_service_url, same_site
from .plan import build_plan


def normalize_url(url: str) -> str:
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    u = urlparse(url)
    return f"{u.scheme}://{u.netloc}{u.path or '/'}"


def _spread(items: list[str], n: int) -> list[str]:
    """Pick n items evenly spread across the list (deterministic)."""
    if len(items) <= n:
        return items
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]


def discover_sitemaps(ctx: Context, fetcher: Fetcher, max_files: int = 6) -> None:
    """Read robots-listed (or default) sitemaps, preferring product sitemaps, within a small request budget."""
    hint = lambda u: 0 if PRODUCT_SITEMAP_RE.search(u) else 1
    lang = ctx.home.lang or "en-us"
    lang_parts = [x for x in re.split(r"[-_]", lang) if x]

    def locale_rank(u: str) -> int:
        name = urlparse(u).path.lower()
        if lang.replace("_", "-") in name:
            return 0
        if len(lang_parts) > 1 and re.search(rf"[-_/]{lang_parts[-1]}[-_./]", name):
            return 1
        if not re.search(r"[-_/][a-z]{2}[-_][a-z]{2}[-_./]", name):
            return 1  # no locale in the name at all
        return 2 if re.search(rf"[-_/]{lang_parts[0]}[-_]", name) else 3

    from_robots = robots_sitemaps(ctx.robots_text)
    ctx.sitemap_in_robots = bool(from_robots)
    queue = sorted(dict.fromkeys(from_robots), key=hint)[:4] or \
        [ctx.base + "/sitemap.xml", ctx.base + "/sitemap_index.xml"]
    urls: list[str] = []
    errors = attempts = 0
    seen: set[str] = set()
    while queue and attempts < max_files:
        sm = queue.pop(0)
        if sm in seen or sm.endswith(".gz"):
            continue
        seen.add(sm)
        attempts += 1
        r = fetcher.get(sm)
        if r.network_error:
            errors += 1
            continue
        if not r.ok or "<loc" not in r.text[:200000].lower():
            continue
        ctx.sitemap_locations.append(sm)
        is_index, locs = parse_sitemap(r.text)
        if is_index:
            children = sorted((c for c in locs if c not in seen), key=lambda c: (hint(c), locale_rank(c)))[:3]
            queue = children + queue
            continue
        locs = locs[:5000]
        urls.extend(locs)
        if hint(sm) == 0:
            ctx.sitemap_hinted_products.update(u for u in locs if not ASSET_RE.search(u)
                                               and urlparse(u).path.strip("/") != "")
        if len(ctx.sitemap_hinted_products) >= 50 or (urls and not queue):
            break
        if len([u for u in urls if is_product_url(u)]) >= 50:
            break
    ctx.sitemap_error = errors > 0 and errors == attempts and not ctx.sitemap_locations
    ctx.sitemap_urls = [u for u in dict.fromkeys(urls) if not ASSET_RE.search(u)]


def choose_pages(ctx: Context, n: int) -> list[str]:
    base = ctx.home.url
    pool_sitemap = [u for u in ctx.sitemap_urls if same_site(u, base)]
    links = [l for l in ctx.home.links if l.startswith("http") and same_site(l, base) and not ASSET_RE.search(l)]
    products = [u for u in pool_sitemap if is_product_url(u) or u in ctx.sitemap_hinted_products]
    # Shopify catalogue handles are a reliable source of product URLs
    pj = ctx.probe("/products.json?limit=5").json()
    if isinstance(pj, dict) and isinstance(pj.get("products"), list):
        products += [urljoin(base, "/products/" + p["handle"]) for p in pj["products"] if p.get("handle")]
    products += [l for l in links if is_product_url(l)]
    home_keys = {base.rstrip("/"), ctx.home.response.url.rstrip("/")}
    products = [u for u in dict.fromkeys(products) if u.rstrip("/") not in home_keys]
    # Prefer pages in the same locale as the homepage (e.g. skip /de-at/... when the homepage is /)
    home_seg = urlparse(base).path.strip("/").split("/")[0].lower()
    loc_re = re.compile(r"^[a-z]{2}([-_][a-z]{2})?$", re.I)

    def foreign(u: str) -> bool:
        seg = urlparse(u).path.strip("/").split("/")[0].lower()
        return bool(loc_re.match(seg)) and seg != home_seg and seg not in ("p", "t", "dp")
    products = [u for u in products if not foreign(u)] + [u for u in products if foreign(u)]
    native = [u for u in products if not foreign(u)]
    picked = _spread(native, n) if len(native) >= n else native + products[len(native):][: n - len(native)]
    if len(picked) < n:  # services, then other informational pages
        services = [u for u in dict.fromkeys(pool_sitemap + links) if is_service_url(u) and u not in picked]
        picked += services[: n - len(picked)]
    if len(picked) < max(3, n // 2):
        home_norm = base.rstrip("/")
        others = [u for u in dict.fromkeys(links + pool_sitemap)
                  if u.rstrip("/") != home_norm and u not in picked and "?" not in u]
        picked += _spread(others, max(3, n // 2) - len(picked))
    return picked[:n]


def detect_commerce(ctx: Context) -> None:
    sig = []
    if ctx.platform in ("Shopify", "WooCommerce", "BigCommerce", "Magento / Adobe Commerce",
                        "PrestaShop", "Salesforce Commerce Cloud"):
        sig.append(f"platform: {ctx.platform}")
    if any(p.nodes_of_type("Product", "ProductGroup", "Offer") for p in ctx.all_pages):
        sig.append("Product/Offer schema")
    if any(ctx.is_product_page(p) for p in ctx.pages if p.ok):
        sig.append("product pages")
    if len(ctx.sitemap_product_urls) >= 3:
        sig.append("product URLs in sitemap")
    if re.search(r"add to (cart|bag|basket)|/cart/add", ctx.home.html, re.I):
        sig.append("add-to-cart on homepage")
    if any(re.search(r"/(cart|basket|bag)/?$", l, re.I) for l in ctx.home.links if l.startswith("http")):
        sig.append("cart link on homepage")
    ctx.commerce_signals = sig
    ctx.is_commerce = bool(sig)


def scan(url: str, pages: int = 10, fetcher: Fetcher | None = None, force_commerce: bool | None = None,
         progress=None) -> ScanResult:
    t0 = time.monotonic()
    say = progress or (lambda msg: None)
    fetcher = fetcher or Fetcher()
    url = normalize_url(url)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    say(f"Fetching {url}")
    home_resp = fetcher.get(url)

    def unreachable(msg: str) -> ScanResult:
        layers = [LayerResult(k, n, status="could not reach", note=msg) for k, n, _, _ in LAYERS]
        return ScanResult(url=url, final_url=home_resp.final_url or url, scanned_at=stamp, tool_version=__version__,
                          reachable=False, overall=None, overall_status="could not reach", layers=layers,
                          pages_sampled=[], platform="unknown", is_commerce=False,
                          requests_made=fetcher.request_count, duration_s=round(time.monotonic() - t0, 1), error=msg)

    if home_resp.network_error:
        return unreachable(f"Homepage could not be fetched: {home_resp.error}")
    if not home_resp.ok:
        # Try once more with a browser UA: some sites block unknown clients outright.
        alt = fetcher.get(url, user_agent=BROWSER_UA)
        if not alt.ok:
            return unreachable(f"Homepage returned HTTP {home_resp.status} (browser UA: HTTP {alt.status}).")
        home_resp = alt

    home = Page.from_response(home_resp)
    fu = urlparse(home_resp.final_url or url)
    base = f"{fu.scheme}://{fu.netloc}"
    say("Probing well-known files")
    probes = fetcher.get_many([base + p for p in PROBE_PATHS])
    probes = {p: probes[base + p] for p in PROBE_PATHS}
    ctx = Context(base=base, home=home, pages=[], probes=probes, fetcher=fetcher,
                  platform=detect_platform(home.html, home_resp.headers))
    say("Reading sitemaps")
    discover_sitemaps(ctx, fetcher)
    targets = choose_pages(ctx, pages)
    say(f"Sampling {len(targets)} pages")
    fetched = fetcher.get_many(targets)
    ctx.pages = [Page.from_response(fetched[u]) for u in targets]
    say("Comparing browser vs AI-agent user agents")
    ctx.ua_tests = {"browser": fetcher.get(home_resp.final_url or url, user_agent=BROWSER_UA)}
    for name, ua in AGENT_UAS.items():
        ctx.ua_tests[name] = fetcher.get(home_resp.final_url or url, user_agent=ua)
    detect_commerce(ctx)
    if force_commerce is not None:
        ctx.is_commerce = force_commerce

    layers = []
    for key, name, _, _ in LAYERS:
        try:
            findings = LAYER_CHECKS[key](ctx)
        except Exception as exc:  # a bug in one layer must not sink the whole report
            findings = [Finding(f"{key}.error", key, "Layer check crashed", weight=1, unknown=True,
                                na_reason=f"{type(exc).__name__}: {exc}")]
        lr = LayerResult(key, name, findings)
        lr.compute()
        layers.append(lr)

    scored = [l for l in layers if l.score is not None]
    total_w = sum(LAYER_WEIGHTS[l.key] for l in scored)
    overall = round(sum(l.score * LAYER_WEIGHTS[l.key] for l in scored) / total_w) if total_w else None
    result = ScanResult(url=url, final_url=home_resp.final_url or url, scanned_at=stamp, tool_version=__version__,
                        reachable=True, overall=overall, overall_status=status_label(overall), layers=layers,
                        pages_sampled=[p.url for p in ctx.pages], platform=ctx.platform,
                        is_commerce=ctx.is_commerce, requests_made=fetcher.request_count,
                        duration_s=round(time.monotonic() - t0, 1))
    result.action_plan = build_plan(result.findings(), result.final_url, ctx.platform)
    return result
