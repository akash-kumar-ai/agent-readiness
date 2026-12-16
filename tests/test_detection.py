"""Shop/platform detection and inner-page sampling (offline fixtures)."""
import json

from agent_readiness.context import detect_platform
from agent_readiness.parse import is_product_url, registrable_domain
from agent_readiness.scanner import scan

from .conftest import FakeFetcher, fixture

HTML = "text/html; charset=utf-8"


def findings(res):
    return {f.id: f for f in res.findings()}


# ---------------------------------------------------------------- bug 1: false shop detection
def saas_fetcher():
    return FakeFetcher({
        "https://saas.test/": (200, HTML, fixture("saas_home.html")),
        "https://saas.test/pricing": (200, HTML, fixture("saas_inner.html")),
        "https://saas.test/payments": (200, HTML, fixture("saas_inner.html").replace("Pricing", "Payments")),
        "https://saas.test/blog/product/page/2": (200, HTML, fixture("saas_inner.html").replace("Pricing", "Updates")),
        "https://saas.test/customers/woocommerce": (200, HTML, fixture("saas_inner.html").replace("Pricing", "Story")),
        "https://saas.test/robots.txt": (200, "text/plain", "User-agent: *\nAllow: /\n"),
    })


def test_saas_mentioning_woocommerce_and_cart_is_not_a_shop():
    res = scan("https://saas.test/", pages=6, fetcher=saas_fetcher())
    assert res.platform == "unknown"
    assert not res.is_commerce and res.to_dict()["commerce_status"] == "no"
    f = findings(res)
    # Product-specific checks and the checkout layer are not applicable, not failures
    assert f["structured.product"].status == "n/a"
    assert "SoftwareApplication" in f["structured.product"].na_reason
    assert not any(k.startswith("structured.product.") for k in f)
    assert f["feed.sitemap_products"].status == "n/a" and f["feed.catalogue_json"].status == "n/a"
    assert f["content.price_visible"].status == "n/a"
    assert res.layer("checkout").score is None and res.layer("checkout").status == "not applicable"
    assert f["structured.organization"].status == "pass"
    # Inner pages were still sampled from links; login/privacy pages skipped
    assert 3 <= len(res.pages_sampled) <= 6
    assert not any("/login" in u or "/privacy" in u for u in res.pages_sampled)


def test_commerce_override_still_works():
    res = scan("https://saas.test/", pages=3, fetcher=saas_fetcher(), force_commerce=True)
    assert res.is_commerce and res.layer("checkout").score is not None


def test_platform_ignores_text_mentions():
    text = "<html><body><p>We integrate with WooCommerce, Shopify (cdn.shopify.com) and Magento_Catalog.</p>" \
           "<p>woocommerce body class? no.</p></body></html>"
    assert detect_platform(text, {}) == "unknown"
    assert detect_platform('<body class="home woocommerce-page">', {}) == "WooCommerce"
    assert detect_platform('<script src="https://cdn.shopify.com/s/files/1/app.js"></script>', {}) == "Shopify"
    assert detect_platform("<script>Shopify.theme = {};</script>", {}) == "Shopify"
    assert detect_platform("<html></html>", {"X-ShopId": "123"}) == "Shopify"
    assert detect_platform('<link href="/static/version1712/frontend/Acme/default/en_US/css/a.css">', {}) \
        == "Magento / Adobe Commerce"


def test_listing_urls_are_not_product_urls():
    assert not is_product_url("https://stripe.com/blog/product/page/2")
    assert is_product_url("https://shop.test/products/trail-tent")
    assert is_product_url("https://www.amazon.in/Some-Thing/dp/B077BFH786/ref=zg_bs")


def test_real_woocommerce_shop_is_detected():
    store_api = json.dumps([{"id": 42, "name": "Blue Mug", "prices": {"price": "2400", "currency_code": "EUR"}}])
    fetcher = FakeFetcher({
        "https://woo.test/": (200, HTML, fixture("woo_home.html")),
        "https://woo.test/product/blue-mug/": (200, HTML, fixture("woo_product.html")),
        "https://woo.test/product/stone-bowl/": (200, HTML, fixture("woo_product.html").replace("Blue Mug", "Stone Bowl")),
        "https://woo.test/wp-json/wc/store/products?per_page=5": (200, "application/json", store_api),
        "https://woo.test/cart": (200, HTML, "<html><body><h1>Cart</h1></body></html>"),
    })
    res = scan("https://woo.test/", pages=4, fetcher=fetcher)
    assert res.platform == "WooCommerce"
    assert res.is_commerce and res.to_dict()["commerce_status"] == "yes"
    assert any("Product/Offer schema" in s for s in res.commerce_signals)
    assert any("add-to-cart" in s for s in res.commerce_signals)
    f = findings(res)
    assert f["structured.product"].status == "pass"
    assert f["feed.catalogue_json"].status == "pass"
    assert res.layer("checkout").score is not None


# ---------------------------------------------------------------- bug 2: inner-page sampling
def portal_fetcher():
    return FakeFetcher({
        "https://www.portal.test/": (200, HTML, fixture("portal_home.html")),
        "https://en.portal.test/": ("->", "https://en.portal.test/wiki/Main_Page"),
        "https://en.portal.test/wiki/Main_Page": (200, HTML, fixture("portal_en_main.html")),
        "https://de.portal.test/": ("->", "https://de.portal.test/wiki/Hauptseite"),
        "https://de.portal.test/wiki/Hauptseite": (200, HTML, fixture("portal_de_main.html")),
        "https://fr.portal.test/": ("->", "https://fr.portal.test/wiki/Accueil"),
        "https://fr.portal.test/wiki/Accueil": (200, HTML, fixture("portal_fr_main.html")),
        "https://es.portal.test/": (200, HTML, fixture("portal_article.html")),
        "https://en.portal.test/wiki/Dog": (200, HTML, fixture("portal_article.html").replace("Article", "Dog")),
        "https://en.portal.test/wiki/Fox": (200, HTML, fixture("portal_article.html").replace("Article", "Fox")),
        "https://en.portal.test/wiki/Owl": (200, HTML, fixture("portal_article.html").replace("Article", "Owl")),
        "https://de.portal.test/wiki/Hund": (200, HTML, fixture("portal_article.html").replace("Article", "Hund")),
        "https://en.portal.test/wiki/Special:Random": (200, HTML, fixture("portal_article.html")),
        "https://en.portal.test/wiki/Talk:Dog": (200, HTML, fixture("portal_article.html")),
    })


def test_homepage_linking_only_to_subdomains_gets_inner_pages():
    res = scan("https://www.portal.test/", pages=6, fetcher=portal_fetcher())
    sampled = res.pages_sampled
    assert len(sampled) == 6, sampled
    assert len(set(sampled)) == 6
    # redirects were followed: subdomain roots are reported by their final URL
    assert "https://en.portal.test/wiki/Main_Page" in sampled
    assert any(u.startswith("https://de.portal.test/") for u in sampled)
    # one level deeper found real articles
    assert "https://en.portal.test/wiki/Dog" in sampled
    # only the top three linked subdomains; never login/cdn hosts, other domains, or wiki meta pages
    assert not any(u.startswith("https://es.portal.test") for u in sampled)
    assert not any(x in u for u in sampled for x in ("login.", "cdn.", "other.test", "Special:", "Talk:"))
    assert not res.is_commerce


def test_sampled_count_is_real_when_little_is_linked():
    html = "<html><head><title>Hi</title></head><body><h1>Hello</h1><a href='/about'>About</a></body></html>"
    res = scan("https://tiny.test/", pages=6, fetcher=FakeFetcher({
        "https://tiny.test/": (200, HTML, html),
        "https://tiny.test/about": (200, HTML, "<html><body><h1>About</h1><p>Us.</p></body></html>")}))
    assert res.pages_sampled == ["https://tiny.test/about"]


def test_registrable_domain():
    assert registrable_domain("en.wikipedia.org") == "wikipedia.org"
    assert registrable_domain("https://www.shop.co.uk/x") == "shop.co.uk"
    assert registrable_domain("www.amazon.in") == "amazon.in"


def test_apex_redirect_to_checkout_host_uses_www():
    page = "<html><head><title>Store</title></head><body><h1>Store</h1></body></html>"
    res = scan("https://brand.test/", pages=2, fetcher=FakeFetcher({
        "https://brand.test/": ("->", "https://us.checkout.brand.test/"),
        "https://us.checkout.brand.test/": (200, HTML, "<html><body>checkout shell</body></html>"),
        "https://www.brand.test/": (200, HTML, page)}))
    assert res.final_url == "https://www.brand.test/"
