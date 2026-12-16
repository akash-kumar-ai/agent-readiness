"""Layer 1 - Feed presence."""
from __future__ import annotations

from ..models import Finding


def run(ctx) -> list[Finding]:
    from . import page_list
    out: list[Finding] = []
    L = "feed"

    # 1. sitemap present
    f = Finding("feed.sitemap", L, "XML sitemap is published", weight=3, severity="high",
                guidance="Publish an XML sitemap (most platforms generate /sitemap.xml automatically) "
                         "listing every product, category and key information page, and keep it up to date.")
    if ctx.sitemap_locations:
        f.score = 1.0
        f.summary = f"Found {len(ctx.sitemap_locations)} sitemap file(s) listing {len(ctx.sitemap_urls)} URLs (sampled)."
        f.evidence = [f"Sitemap: {u}" for u in ctx.sitemap_locations[:5]]
    elif ctx.sitemap_error:
        f.unknown = True
        f.na_reason = "Sitemap requests failed (network error)."
    else:
        f.score = 0.0
        f.summary = "No XML sitemap found in robots.txt, /sitemap.xml or /sitemap_index.xml."
    out.append(f)

    # 2. referenced in robots.txt
    f = Finding("feed.sitemap_in_robots", L, "Sitemap is referenced in robots.txt", weight=1, severity="low",
                guidance="Add a line `Sitemap: https://yourdomain/sitemap.xml` to robots.txt so crawlers "
                         "and agents find the sitemap without guessing.")
    if ctx.robots.network_error:
        f.unknown = True
        f.na_reason = "robots.txt could not be fetched."
    else:
        f.score = 1.0 if ctx.sitemap_in_robots else 0.0
        f.summary = ("robots.txt contains a Sitemap: line." if ctx.sitemap_in_robots
                     else "robots.txt has no Sitemap: line.")
    out.append(f)

    # 3. product URLs listed in sitemap (commerce only)
    f = Finding("feed.sitemap_products", L, "Product pages are listed in the sitemap", weight=2, severity="medium",
                guidance="Make sure the sitemap (or a dedicated product sitemap) lists every live product page, "
                         "and removes discontinued ones.")
    if not ctx.is_commerce:
        f.na_reason = "No commerce signals detected."
    elif not ctx.sitemap_locations:
        f.score = 0.0
        f.summary = "No sitemap, so no product URLs are listed."
    else:
        n = len(ctx.sitemap_product_urls)
        f.score = 1.0 if n >= 3 else (0.5 if n else 0.0)
        f.summary = f"{n} product-like URLs found in the sitemap sample."
        f.evidence = [f"e.g. {u}" for u in ctx.sitemap_product_urls[:3]]
    out.append(f)

    # 4. a discoverable feed (RSS/Atom/product feed/JSON catalogue)
    f = Finding("feed.discoverable", L, "A machine-readable feed is discoverable", weight=3, severity="high",
                guidance="Expose a product feed agents can find: link it from the homepage with "
                         "<link rel=\"alternate\" type=\"application/rss+xml\" ...>, keep the platform's public "
                         "catalogue endpoint enabled (e.g. Shopify /products.json, WooCommerce Store API), and "
                         "submit a Google Merchant Center feed. Non-shop sites can publish an RSS/Atom feed.")
    found = []
    for link in ctx.home.feed_links:
        found.append(f"<link rel=alternate> on homepage: {link}")
    for path in ("/feed", "/rss.xml", "/collections/all.atom"):
        r = ctx.probe(path)
        if r.ok and ("xml" in r.content_type or "<rss" in r.text[:500] or "<feed" in r.text[:500]):
            found.append(f"Feed at {path} (HTTP {r.status})")
    if _products_json(ctx):
        found.append("Shopify catalogue JSON at /products.json")
    if _wc_store(ctx):
        found.append("WooCommerce Store API at /wp-json/wc/store/products")
    if any("merchant" in u.lower() or "google-shopping" in u.lower() for u in ctx.home.links):
        found.append("Homepage links to a Merchant/shopping feed")
    f.score = 1.0 if found else 0.0
    f.summary = f"{len(found)} feed source(s) found." if found else \
        "No RSS/Atom/product feed linked from the homepage or at common feed paths."
    f.evidence = found[:6]
    out.append(f)

    # 5. structured catalogue API (commerce)
    f = Finding("feed.catalogue_json", L, "Catalogue is available as structured JSON", weight=2, severity="medium",
                guidance="If your platform offers a public, read-only catalogue endpoint (Shopify /products.json, "
                         "WooCommerce Store API) keep it enabled; otherwise consider a JSON or Merchant Center feed "
                         "with title, price, currency, availability, GTIN and URL for every product.")
    if not ctx.is_commerce:
        f.na_reason = "No commerce signals detected."
    else:
        srcs = [s for s, ok in (("/products.json", _products_json(ctx)),
                                ("/wp-json/wc/store/products", _wc_store(ctx))) if ok]
        f.score = 1.0 if srcs else 0.0
        f.summary = ("Public catalogue JSON at " + ", ".join(srcs)) if srcs else \
            "No public catalogue JSON endpoint found (checked Shopify and WooCommerce paths)."
    out.append(f)
    return out


def _products_json(ctx) -> bool:
    d = ctx.probe("/products.json?limit=5").json()
    return isinstance(d, dict) and isinstance(d.get("products"), list)


def _wc_store(ctx) -> bool:
    d = ctx.probe("/wp-json/wc/store/products?per_page=5").json()
    return isinstance(d, list) and (not d or isinstance(d[0], dict) and "prices" in d[0])
