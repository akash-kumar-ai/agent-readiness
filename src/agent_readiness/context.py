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
    is_commerce: bool = False
    commerce_signals: list[str] = field(default_factory=list)
    ua_tests: dict[str, Response] = field(default_factory=dict)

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


PLATFORM_MARKERS = [
    ("Shopify", [r"cdn\.shopify\.com", r"Shopify\.shop", r"myshopify\.com"]),
    ("WooCommerce", [r"woocommerce", r"wc-block", r"/wp-json/wc/"]),
    ("BigCommerce", [r"bigcommerce\.com", r"stencil-utils"]),
    ("Magento / Adobe Commerce", [r"Magento_", r"mage/cookies", r"requirejs-config"]),
    ("Squarespace", [r"squarespace\.com", r"static1\.squarespace"]),
    ("Wix", [r"wixstatic\.com", r"_wixCssImports", r"wix-code"]),
    ("Webflow", [r"webflow\.(com|io)", r"data-wf-page"]),
    ("PrestaShop", [r"prestashop"]),
    ("Salesforce Commerce Cloud", [r"demandware", r"dwanalytics"]),
    ("WordPress", [r"wp-content/", r"wp-includes/"]),
]


def detect_platform(html: str, headers: dict) -> str:
    h = " ".join(f"{k}:{v}" for k, v in headers.items())
    for name, pats in PLATFORM_MARKERS:
        if any(re.search(p, html, re.I) or re.search(p, h, re.I) for p in pats):
            return name
    if any(k.lower().startswith("x-shopify") for k in headers):
        return "Shopify"
    return "unknown"
