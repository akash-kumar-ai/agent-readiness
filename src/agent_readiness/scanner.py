"""Orchestrates a scan: fetch, discover pages, run the six layers, score."""
from __future__ import annotations

import re
import time
from urllib.parse import urljoin, urlparse

from . import __version__
from .checks import LAYER_CHECKS
from .context import (PRODUCT_SITEMAP_RE, PROBE_PATHS, SHOP_PLATFORMS, Context, parse_sitemap,
                      platform_evidence, robots_sitemaps, shopify_catalogue, woo_store_api)
from .fetcher import AGENT_UAS, BROWSER_UA, Fetcher
from .models import LAYER_NAMES, LAYER_WEIGHTS, LAYERS, Finding, LayerResult, ScanResult, status_label
from .parse import (ASSET_RE, Page, host_of, is_product_url, is_service_url, make_soup, norm_type,
                    registrable_domain, same_registrable, same_site, walk)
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
    return picked[:n]


# ------------------------------------------------------------------ sampling fallback
SKIP_PATH_RE = re.compile(
    r"/(log-?in|log-?out|sign-?in|sign-?up|signin|signup|register|account|my-?account|auth|oauth|sso|password|"
    r"ap/signin|gp/(history|css|yourstore|cart|sign-?in)|order-history|wishlist|customer-preferences|"
    r"cart|basket|bag|checkout|privacy|terms|tos|legal|cookies?|cookie-policy|gdpr|imprint|impressum|"
    r"disclaimer|accessibility-statement|copyright|licen[cs]e|cdn-cgi|wp-admin|wp-login\.php|feed|rss|search|"
    r"w/index\.php)(/|$|\.|\?)|/wiki/(special|talk|user|user_talk|file|template|help|wikipedia|mediawiki)[:%]",
    re.I)
SKIP_HOST_LABELS = {"checkout", "account", "accounts", "login", "signin", "auth", "id", "sso", "secure", "pay",
                    "payments", "status", "api", "cdn", "static", "assets", "img", "images", "media", "upload",
                    "uploads", "mail", "email", "click", "links", "track", "tracking", "analytics", "ads"}
CONTENT_PATH_RE = re.compile(r"/(wiki|blog|blogs|articles?|news|stories|guides?|docs?|learn|help|support|faq|"
                             r"about|features?|collections?|categor(y|ies)|shop|store|b|c|l|s|departments?|"
                             r"pricing|plans?|solutions?|services?|products?|customers|resources)(/|$)", re.I)
TRACKING_PARAMS_RE = re.compile(r"^(utm_\w+|ref_?|_encoding|pf_rd_\w+|pd_rd_\w+|content-id|ie|gclid|fbclid|"
                                r"mc_\w+|_ga|spm|trk)$", re.I)
HOME_PATH_RE = re.compile(r"^/(index\.\w+|ref=[^/]*|home/?)?$", re.I)


def url_key(url: str) -> str:
    """Dedup key: host without www, path without trailing slash, query without tracking parameters."""
    u = urlparse(url)
    m = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})(?:/|$)", u.path)
    if m:  # Amazon-style product URLs carry slugs, ref= segments and session ids around the same ASIN
        return f"{(u.hostname or '').lower().removeprefix('www.')}/dp/{m.group(1)}"
    path = re.sub(r"/ref=[^/]*$", "", u.path or "/").rstrip("/") or "/"
    q = "&".join(sorted(kv for kv in u.query.split("&") if kv and not TRACKING_PARAMS_RE.match(kv.split("=")[0])))
    return f"{(u.hostname or '').lower().removeprefix('www.')}{path}" + (f"?{q}" if q else "")


def is_home_like(url: str, home_keys: set[str]) -> bool:
    return url_key(url) in home_keys or (HOME_PATH_RE.match(urlparse(url).path or "/") is not None
                                         and host_of(url).removeprefix("www.") in
                                         {k.split("/")[0] for k in home_keys})


def link_rank(url: str) -> tuple:
    """Lower is better: product pages, then service/content pages, then everything else."""
    u = urlparse(url)
    depth = len([x for x in u.path.split("/") if x])
    if is_product_url(url):
        tier = 0
    elif is_service_url(url):
        tier = 1
    elif CONTENT_PATH_RE.search(u.path) or depth >= 2:
        tier = 2
    elif depth == 1:
        tier = 3
    else:
        tier = 4  # bare subdomain roots; useful but they often redirect to a homepage-like page
    return (tier, 1 if u.query else 0, len(url))


def collect_links(page: Page, base: str, allowed_hosts: set[str] | None, sub_limit: int = 3) -> list[str]:
    """Same-site links first, then links to the top few subdomains of the same registrable domain."""
    same, sub, sub_counts = [], [], {}
    for l in page.links:
        if not l.startswith(("http://", "https://")) or ASSET_RE.search(l):
            continue
        path_q = urlparse(l).path + ("?" + urlparse(l).query if urlparse(l).query else "")
        if SKIP_PATH_RE.search(path_q):
            continue
        h = host_of(l)
        if same_site(l, base) or (allowed_hosts is not None and h in allowed_hosts):
            same.append(l)
        elif same_registrable(l, base) and h.split(".")[0] not in SKIP_HOST_LABELS:
            sub.append(l)
            sub_counts[h] = sub_counts.get(h, 0) + 1
    # Keep only the most-linked subdomains (stable order of first appearance breaks ties).
    order = {h: i for i, h in enumerate(dict.fromkeys(host_of(l) for l in sub))}
    top = set(sorted(sub_counts, key=lambda h: (-sub_counts[h], order[h]))[:sub_limit])
    sub = [l for l in sub if host_of(l) in top]
    same = sorted(dict.fromkeys(same), key=link_rank)
    sub = sorted(dict.fromkeys(sub), key=link_rank)
    # Interleave subdomains so one subdomain does not take every slot.
    by_host: dict[str, list[str]] = {}
    for l in sub:
        by_host.setdefault(host_of(l), []).append(l)
    inter = []
    while any(by_host.values()):
        for h in list(by_host):
            if by_host[h]:
                inter.append(by_host[h].pop(0))
    return same + inter


def fill_sample(ctx: Context, fetcher: Fetcher, targets: list[str], n: int, say=lambda m: None) -> list[Page]:
    """Fetch the chosen targets, drop homepage duplicates, then top up from links (one level deep, then two)."""
    home_keys = {url_key(ctx.home.url), url_key(ctx.home.response.url), url_key(ctx.base + "/")}
    seen_keys = set(home_keys)
    pages: list[Page] = []

    def accept(page: Page, keep_errors: bool) -> bool:
        keys = {url_key(page.url), url_key(page.response.url)}
        if keys & seen_keys or is_home_like(page.url, home_keys):
            return False
        if not page.ok and not keep_errors:
            return False
        if page.ok and not page.response.looks_html:
            return False
        seen_keys.update(keys)
        pages.append(page)
        return True

    if targets:
        fetched = fetcher.get_many(targets)
        for u in targets:
            accept(Page.from_response(fetched[u]), keep_errors=True)  # broken listed pages are a real finding
    if len(pages) >= n:
        return pages[:n]

    allowed_hosts = {host_of(ctx.base), host_of(ctx.home.url)}
    tried: set[str] = set(targets)

    def top_up(candidates: list[str], budget: int) -> None:
        cands = [c for c in candidates if c not in tried and url_key(c) not in seen_keys]
        while cands and len(pages) < n and budget > 0:
            batch = cands[: min(budget, max(2, (n - len(pages)) + 1))]
            cands = cands[len(batch):]
            budget -= len(batch)
            tried.update(batch)
            res = fetcher.get_many(batch)
            for u in batch:
                if len(pages) >= n:
                    break
                p = Page.from_response(res[u])
                if accept(p, keep_errors=False):
                    allowed_hosts.add(host_of(p.url))

    say("Few pages from sitemaps; following homepage links")
    top_up(collect_links(ctx.home, ctx.base, None), budget=2 * n + 2)
    if len(pages) < n:
        say("Following links one level deeper")
        seeds = sorted([p for p in pages if p.ok], key=lambda p: link_rank(p.url))
        if not seeds:
            seeds = [ctx.home]
        deeper: list[str] = []
        per_seed = max(4, n)
        for sp in seeds[:4]:
            deeper += [l for l in collect_links(sp, ctx.base, allowed_hosts | {host_of(sp.url)})
                       if host_of(l) in allowed_hosts | {host_of(sp.url)}][:per_seed]
        # round-robin across seeds for variety
        top_up(sorted(dict.fromkeys(deeper), key=lambda l: (link_rank(l)[0], deeper.index(l))), budget=2 * n + 2)
    _prefer_products(pages, n, fetcher, accept, tried, seen_keys, allowed_hosts | {host_of(ctx.home.url)}, ctx)
    return pages[:n]


def _prefer_products(pages, n, fetcher, accept, tried, seen_keys, hosts, ctx) -> None:
    """Link-crawled samples of a shop are often category/landing pages. When none of the sampled pages is a
    product page, look one level deeper for product links and swap a few in."""
    have = [p for p in pages if p.ok and is_product_url(p.url)]
    want = max(1, min(3, n // 2)) - len(have)
    if want <= 0:
        return
    cands: list[str] = []
    keys: set[str] = set()
    for src in [p for p in pages if p.ok] + [ctx.home]:
        for l in src.links:
            if l.startswith("http") and host_of(l) in hosts and is_product_url(l) and l not in tried:
                k = url_key(l)
                if k not in seen_keys and k not in keys:
                    keys.add(k)
                    cands.append(l)
    if not cands:
        return
    # Spread picks across source pages/categories rather than taking the first few links of one list.
    picks = _spread(cands, min(len(cands), want + 1))
    tried.update(picks)
    res = fetcher.get_many(picks)
    added = 0
    for u in picks:
        if added >= want:
            break
        before = len(pages)
        if accept(Page.from_response(res[u]), keep_errors=False):
            added += 1
            if before >= n:  # replace the least useful non-product page so the sample size stays n
                newp = pages.pop()
                worst = max((p for p in pages if not is_product_url(p.url)), key=lambda p: link_rank(p.url),
                            default=None)
                if worst is not None:
                    pages[pages.index(worst)] = newp


# ------------------------------------------------------------------ commerce detection
ATC_TEXT_RE = re.compile(r"^\s*(add to (cart|bag|basket|trolley)|buy (it )?now|add to order)\s*$", re.I)
ATC_ATTR_RE = re.compile(r"add[-_ ]?to[-_ ]?(cart|bag|basket)|addtocart|buy[-_]?now|product[-_]form", re.I)
CART_FORM_ACTION_RE = re.compile(r"(/cart/add|add-to-cart|addtocart|/basket/add|/cart\.php|wc-ajax=add_to_cart)",
                                 re.I)
NON_RETAIL_PARENTS = {"SoftwareApplication", "WebApplication", "MobileApplication", "Service", "Event",
                      "Course", "Membership", "Trip", "FinancialProduct"}


def add_to_cart_controls(page: Page) -> bool:
    """A real add-to-cart control in the HTML (form/button/input), not the words in prose or CSS."""
    if not page.html or not re.search(r"cart|basket|bag|buy", page.html, re.I):
        return False
    soup = make_soup(page.html)
    for f in soup.find_all("form"):
        if CART_FORM_ACTION_RE.search(f.get("action") or ""):
            return True
    for el in soup.find_all(["button", "input"]):
        if el.name == "input" and (el.get("type") or "").lower() not in ("submit", "button", "image"):
            continue
        label = el.get_text(" ", strip=True) if el.name == "button" else (el.get("value") or "")
        attrs = " ".join(str(el.get(k) or "") for k in ("id", "name", "class", "data-action", "aria-label"))
        if isinstance(el.get("class"), list):
            attrs += " " + " ".join(el.get("class"))
        if ATC_TEXT_RE.match(label or "") or ATC_ATTR_RE.search(attrs):
            return True
    return False


def retail_schema(page: Page) -> bool:
    """Product/ProductGroup schema, or an Offer that is not attached to software/services/events."""
    if page.nodes_of_type("Product", "ProductGroup", "IndividualProduct", "ProductModel"):
        return True
    for n in walk(page.jsonld):
        types = set(norm_type(n.get("@type")))
        if types & NON_RETAIL_PARENTS:
            continue
        for o in (n.get("offers") if isinstance(n.get("offers"), list) else [n.get("offers")]):
            if isinstance(o, dict) and "Offer" in "".join(norm_type(o.get("@type"))) and \
                    not types & {"WebPage", "WebSite", "Organization"}:
                return True
    return False


def detect_commerce(ctx: Context) -> None:
    """Classify the site as a shop (yes), not a shop (no) or unclear (uncertain) from hard evidence only."""
    strong, weak = [], []
    if ctx.platform in SHOP_PLATFORMS:
        strong.append(f"platform: {ctx.platform}")
    schema_pages = [p for p in ctx.all_pages if retail_schema(p)]
    if schema_pages:
        strong.append(f"Product/Offer schema on {len(schema_pages)} page(s)")
    priced_og = [p for p in ctx.all_pages if p.og.get("og:type", "").lower().startswith("product")
                 and re.search(r"product:price:amount|og:price:amount", p.html, re.I)]
    if priced_og:
        strong.append("og:type=product with price tags")
    if shopify_catalogue(ctx.probe("/products.json?limit=5")):
        strong.append("Shopify catalogue JSON (/products.json)")
    if woo_store_api(ctx.probe("/wp-json/wc/store/products?per_page=5")):
        strong.append("WooCommerce Store API catalogue")
    atc = [p for p in ctx.all_pages if add_to_cart_controls(p)]
    if atc:
        strong.append(f"add-to-cart control on {len(atc)} page(s)")
    # Weak hints: words and URL shapes. They never make a site a shop on their own.
    if any(is_product_url(p.url) for p in ctx.pages if p.ok):
        weak.append("product-like URLs among sampled pages")
    if len(ctx.sitemap_product_urls) >= 3:
        weak.append("product-like URLs in sitemap")
    if any(re.search(r"/(cart|basket|bag)(/|\.html?|$)", urlparse(l).path, re.I)
           for l in ctx.home.links if l.startswith("http")):
        weak.append("cart link on homepage")
    ctx.commerce_signals = strong
    ctx.commerce_hints = weak
    ctx.commerce_status = "yes" if strong else ("uncertain" if weak else "no")
    ctx.is_commerce = ctx.commerce_status == "yes"


def _alternate_home(url: str, resp, fetcher: Fetcher):
    """example.com redirecting to a checkout/account host (e.g. a headless shop's Shopify domain):
    use www.example.com when it serves the real storefront."""
    src, dst = host_of(url), host_of(resp.final_url or url)
    if not resp.ok or src == dst or src.startswith("www.") or not same_registrable(src, dst):
        return None
    if dst.split(".")[0] not in SKIP_HOST_LABELS and ".checkout." not in f".{dst}":
        return None
    alt = fetcher.get(f"{urlparse(url).scheme}://www.{src}{urlparse(url).path or '/'}")
    if alt.ok and alt.looks_html and host_of(alt.final_url or alt.url) == f"www.{src}":
        return alt
    return None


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
    alt = _alternate_home(url, home_resp, fetcher)
    if alt is not None:
        say(f"{url} redirects to {home_resp.final_url}; using {alt.final_url or alt.url} instead")
        home_resp = alt

    home = Page.from_response(home_resp)
    fu = urlparse(home_resp.final_url or url)
    base = f"{fu.scheme}://{fu.netloc}"
    say("Probing well-known files")
    probes = fetcher.get_many([base + p for p in PROBE_PATHS])
    probes = {p: probes[base + p] for p in PROBE_PATHS}
    plat, plat_ev = platform_evidence(home.html, home_resp.headers, probes)
    ctx = Context(base=base, home=home, pages=[], probes=probes, fetcher=fetcher,
                  platform=plat, platform_evidence=plat_ev)
    say("Reading sitemaps")
    discover_sitemaps(ctx, fetcher)
    targets = choose_pages(ctx, pages)
    say(f"Sampling up to {pages} pages ({len(targets)} from sitemaps/catalogue)")
    ctx.pages = fill_sample(ctx, fetcher, targets, pages, say)
    say(f"Sampled {len(ctx.pages)} pages")
    say("Comparing browser vs AI-agent user agents")
    ctx.ua_tests = {"browser": fetcher.get(home_resp.final_url or url, user_agent=BROWSER_UA)}
    for name, ua in AGENT_UAS.items():
        ctx.ua_tests[name] = fetcher.get(home_resp.final_url or url, user_agent=ua)
    detect_commerce(ctx)
    if force_commerce is not None:
        ctx.is_commerce = force_commerce
        ctx.commerce_status = "yes" if force_commerce else "no"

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
                        duration_s=round(time.monotonic() - t0, 1), commerce_status=ctx.commerce_status,
                        commerce_signals=ctx.commerce_signals or
                        [f"hint: {h}" for h in ctx.commerce_hints])
    result.action_plan = build_plan(result.findings(), result.final_url, ctx.platform)
    return result
