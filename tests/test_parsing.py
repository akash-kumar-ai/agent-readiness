from agent_readiness import robots
from agent_readiness.checks.structured import page_product_fields
from agent_readiness.context import parse_sitemap, robots_sitemaps
from agent_readiness.fetcher import Response
from agent_readiness.parse import Page, extract_jsonld, is_product_url, make_soup

from .conftest import fixture


def page(name, url="https://shop.test/x"):
    return Page.from_response(Response(url=url, final_url=url, status=200,
                                       headers={"Content-Type": "text/html"}, text=fixture(name)))


def test_jsonld_graph_and_invalid_blocks():
    nodes, errors = extract_jsonld(make_soup(fixture("home.html")))
    assert errors == 1
    assert nodes[0]["@type"] == "Organization"
    nodes, errors = extract_jsonld(make_soup(fixture("product.html")))
    assert errors == 0 and nodes[0]["@type"] == "Product"


def test_product_fields():
    p = page("product.html", "https://shop.test/products/trail-tent")
    got = page_product_fields(p)
    assert {"price", "priceCurrency", "availability", "brand", "identifier"} <= got
    assert "shippingDetails" not in got and "hasMerchantReturnPolicy" not in got
    assert page_product_fields(page("product_bare.html")) is None


def test_page_metrics():
    p = page("home.html", "https://shop.test/")
    assert p.h1 == 1 and p.h2 == 1
    assert p.images == 2 and p.images_missing_alt == 1
    assert "https://shop.test/feed.xml" in p.feed_links
    assert p.meta_description.startswith("Fern & Pine")
    bare = page("product_bare.html")
    assert bare.js_dependent and not p.js_dependent


def test_robots_rules():
    groups = robots.parse(fixture("robots.txt"))
    assert robots.is_allowed(groups, "GPTBot", "https://shop.test/")[0] is False
    assert robots.is_allowed(groups, "CCBot", "https://shop.test/a")[0] is False
    assert robots.is_allowed(groups, "OAI-SearchBot", "https://shop.test/products/x")[0] is True
    assert robots.is_allowed(groups, "OAI-SearchBot", "https://shop.test/admin/x")[0] is False
    assert robots.is_allowed(groups, "PerplexityBot", "https://shop.test/products/day-pack")[0] is False
    assert robots.is_allowed(groups, "PerplexityBot", "https://shop.test/products/trail-tent")[0] is True
    assert robots_sitemaps(fixture("robots.txt")) == ["https://shop.test/sitemap.xml"]


def test_robots_wildcards():
    groups = robots.parse("User-agent: *\nDisallow: /*.pdf$\nDisallow: /search*\n")
    assert not robots.is_allowed(groups, "x", "https://a/b/file.pdf")[0]
    assert robots.is_allowed(groups, "x", "https://a/b/file.pdf?x=1")[0]
    assert not robots.is_allowed(groups, "x", "https://a/search?q=1")[0]


def test_sitemap_and_urls():
    is_index, locs = parse_sitemap(fixture("sitemap.xml"))
    assert not is_index and len(locs) == 4
    assert is_product_url("https://a.com/products/foo") and not is_product_url("https://a.com/about")
