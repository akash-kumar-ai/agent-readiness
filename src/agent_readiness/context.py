"""Everything gathered about a site before the checks run."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from html import unescape

from .fetcher import Fetcher, Response
from .parse import Page, is_product_url

PROBE_PATHS = [
    "/robots.txt", "/llms.txt", "/llms-full.txt",
    "/.well-known/ai-plugin.json", "/.well-known/mcp.json", "/.well-known/mcp",
    "/.well-known/agent.json", "/.well-known/agent-card.json", "/.well-known/security.txt",
    "/.well-known/ucp", "/products.json?limit=5", "/wp-json/wc/store/products?per_page=5",
    "/openapi.json", "/swagger.json", "/api-docs", "/cart", "/checkout",
    "/feed", "/rss.xml", "/collections/all.atom",
]


@dataclass
class Context:
    base: str
    home: Page
    pages: list[Page]
    probes: dict[str, Response]
    fetcher: Fetcher
    sitemap_locations: list[str] = field(default_factory=list)  # sitemap files that loaded
    sitemap_in_robots: bool = False
    sitemap_urls: list[str] = field(default_factory=list)       # page URLs listed in sitemaps
    sitemap_error: bool = False
    sitemap_hinted_products: set = field(default_factory=set)  # URLs from product-named sitemaps
    platform: str = "unknown"
    platform_evidence: list[str] = field(default_factory=list)
    is_commerce: bool = False
    commerce_status: str = "no"                                 # yes | uncertain | no
    commerce_signals: list[str] = field(default_factory=list)   # strong evidence of a real shop
    commerce_hints: list[str] = field(default_factory=list)     # weak hints that alone do not count
    ua_tests: dict[str, Response] = field(default_factory=dict)

    @property
    def commerce_na_reason(self) -> str:
        if self.commerce_status == "uncertain":
            return ("Shop evidence is inconclusive (only " + ", ".join(self.commerce_hints) + "); no Product/Offer "
                    "schema, shop platform, add-to-cart control or catalogue feed was found, so shop checks were "
                    "skipped. Use --commerce yes to force them.")
        soft = sorted({t for p in self.all_pages for t in p.all_types()} &
                      {"SoftwareApplication", "WebApplication", "MobileApplication", "Service"})
        if soft:
            return (f"Not a shop: the site describes itself with {', '.join(soft)} schema rather than retail "
                    "products, so Product schema and checkout are not expected.")
        return "No shop evidence (Product/Offer schema, shop platform, add-to-cart control or catalogue feed) found."

    def probe(self, path: str) -> Response:
        return self.probes.get(path) or Response(url=self.base + path, error="not probed")

    @property
    def robots(self) -> Response:
        return self.probe("/robots.txt")

    @property
    def robots_text(self) -> str:
        r = self.robots
        if r.ok and not r.looks_html:
            return r.text
        return ""

    @property
    def all_pages(self) -> list[Page]:
        return [self.home] + [p for p in self.pages if p.ok]

    @property
    def product_pages(self) -> list[Page]:
        return [p for p in self.pages if p.ok and self.is_product_page(p)]

    def is_product_page(self, p: Page) -> bool:
        return page_is_product(p) or p.url in self.sitemap_hinted_products or \
            p.response.url in self.sitemap_hinted_products

    @property
    def sitemap_product_urls(self) -> list[str]:
        return [u for u in self.sitemap_urls if is_product_url(u) or u in self.sitemap_hinted_products]

    def text_probe(self, path: str) -> Response | None:
        """A probe that returned real non-HTML text (filters soft-404 HTML pages)."""
        r = self.probe(path)
        if r.ok and r.text.strip() and not r.looks_html:
            return r
        return None


def page_is_product(p: Page) -> bool:
    if p.nodes_of_type("Product", "ProductGroup"):
        return True
    if p.og.get("og:type", "").lower().startswith("product"):
        return True
    return is_product_url(p.url)


PRODUCT_SITEMAP_RE = re.compile(r"product|pdp|[-_]items?[-_.]", re.I)

LOC_RE = re.compile(r"<loc>\s*(.*?)\s*</loc>", re.I | re.S)


def parse_sitemap(text: str) -> tuple[bool, list[str]]:
    """Return (is_index, locs)."""
    is_index = "<sitemapindex" in text[:2000].lower()
    locs = [unescape(m).strip() for m in LOC_RE.findall(text)]
    return is_index, locs


def robots_sitemaps(robots_text: str) -> list[str]:
    return [m.strip() for m in re.findall(r"(?im)^\s*sitemap\s*:\s*(\S+)", robots_text)]


# Platform detection relies on hard technical fingerprints only: asset URLs inside src/href attributes,
# platform JavaScript globals, body classes, response headers and working platform APIs. Words in the
# page copy ("we integrate with WooCommerce", "Shopify partner") never count.
_ATTR = r"""(?:src|href|srcset|data-src|data-srcset|content|action)\s*=\s*["'][^"']*?"""
SHOP_PLATFORMS = ("Shopify", "WooCommerce", "BigCommerce", "Magento / Adobe Commerce", "PrestaShop",
                  "Salesforce Commerce Cloud")

PLATFORM_MARKERS = [
    ("Shopify", [_ATTR + r"(?:https?:)?//cdn\.shopify\.com/", _ATTR + r"/cdn/shop/",
                 r"\bShopify\.(?:theme|shop|routes|locale)\s*=", r"""["']shopify-features["']""",
                 r"\bShopifyAnalytics\.meta\b"]),
    ("WooCommerce", [_ATTR + r"/wp-content/plugins/woocommerce/",
                     r"""<body[^>]*\bclass\s*=\s*["'][^"']*\bwoocommerce(?:-page|-js|-no-js)?\b""",
                     r"\b(?:woocommerce_params|wc_add_to_cart_params|wc_cart_fragments_params)\b\s*=",
                     _ATTR + r"[?&]wc-ajax="]),
    ("BigCommerce", [_ATTR + r"(?:https?:)?//cdn\d*\.bigcommerce\.com/", r"\bstencilUtils\b|stencil-utils",
                     r"\bBCData\s*="]),
    ("Magento / Adobe Commerce", [_ATTR + r"/static/(?:version\d+/)?frontend/[\w-]+/[\w-]+/",
                                  _ATTR + r"/static/version\d+/", r"""data-mage-init\s*=""",
                                  r"""["']Magento_\w+/js/""", r"\bmage/cookies\b"]),
    ("PrestaShop", [r"\bvar\s+prestashop\s*=", r"""<meta[^>]+name=["']generator["'][^>]+PrestaShop""",
                    _ATTR + r"/modules/ps_\w+/"]),
    ("Salesforce Commerce Cloud", [_ATTR + r"/on/demandware\.(?:static|store)/", r"\bdwanalytics\b"]),
    ("Squarespace", [_ATTR + r"(?:https?:)?//(?:static1|images)\.squarespace(?:-cdn)?\.com/",
                     r"\bStatic\.SQUARESPACE_CONTEXT\b"]),
    ("Wix", [_ATTR + r"(?:https?:)?//static\.(?:wixstatic|parastorage)\.com/", r"\b_wixCssImports\b",
             r"""<meta[^>]+name=["']generator["'][^>]+Wix\.com"""]),
    ("Webflow", [r"""\bdata-wf-(?:page|site)\s*=""",
                 _ATTR + r"(?:https?:)?//(?:assets|uploads|cdn\.prod)\.website-files\.com/"]),
    ("WordPress", [_ATTR + r"/wp-(?:content|includes)/",
                   r"""<meta[^>]+name=["']generator["'][^>]+WordPress"""]),
]

# Response headers that identify a platform outright.
HEADER_MARKERS = [
    ("Shopify", lambda k, v: k.startswith("x-shopify") or k in ("x-shopid", "x-shardid")
     or (k == "powered-by" and "shopify" in v)),
    ("BigCommerce", lambda k, v: k.startswith("x-bc-")),
    ("Magento / Adobe Commerce", lambda k, v: k.startswith("x-magento")),
    ("Salesforce Commerce Cloud", lambda k, v: k.startswith("x-dw-") or "demandware" in v),
    ("Wix", lambda k, v: k.startswith("x-wix-")),
]


def shopify_catalogue(resp: Response | None) -> bool:
    """A working Shopify /products.json (not a soft-404 page or an unrelated JSON document)."""
    d = resp.json() if resp is not None else None
    prods = d.get("products") if isinstance(d, dict) else None
    return isinstance(prods, list) and (not prods or isinstance(prods[0], dict) and "handle" in prods[0])


def woo_store_api(resp: Response | None) -> bool:
    d = resp.json() if resp is not None else None
    return isinstance(d, list) and (not d or isinstance(d[0], dict) and "prices" in d[0])


def platform_evidence(html: str, headers: dict, probes: dict | None = None) -> tuple[str, list[str]]:
    """Return (platform, evidence) using technical fingerprints only."""
    hdrs = {str(k).lower(): str(v).lower() for k, v in (headers or {}).items()}
    for name, test in HEADER_MARKERS:
        hit = next((k for k, v in hdrs.items() if test(k, v)), None)
        if hit:
            return name, [f"response header {hit}"]
    probes = probes or {}
    if shopify_catalogue(probes.get("/products.json?limit=5")):
        return "Shopify", ["working /products.json catalogue"]
    if woo_store_api(probes.get("/wp-json/wc/store/products?per_page=5")):
        return "WooCommerce", ["working /wp-json/wc/store/products"]
    html = html or ""
    for name, pats in PLATFORM_MARKERS:
        for pat in pats:
            m = re.search(pat, html, re.I)
            if m:
                return name, [f"page source: {m.group(0)[-80:]}"]
    return "unknown", []


def detect_platform(html: str, headers: dict, probes: dict | None = None) -> str:
    return platform_evidence(html, headers, probes)[0]
