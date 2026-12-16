from pathlib import Path

import pytest

from agent_readiness.fetcher import Fetcher, Response

FIX = Path(__file__).parent / "fixtures"


class FakeFetcher(Fetcher):
    """Serves fixture files instead of touching the network."""

    def __init__(self, routes: dict[str, tuple[int, str, str]]):
        super().__init__(delay=0)
        self.routes = routes

    def _do_get(self, url, user_agent):
        final, hops = url, 0
        while final in self.routes and self.routes[final][0] == "->" and hops < 5:  # ("->", target) = redirect
            final, hops = self.routes[final][1], hops + 1
        if final in self.routes:
            status, ctype, body = self.routes[final]
            return Response(url=url, final_url=final, status=status, headers={"Content-Type": ctype},
                            text=body, elapsed=0.05)
        return Response(url=url, final_url=url, status=404, headers={"Content-Type": "text/html"},
                        text="<html><body>Not found</body></html>", elapsed=0.05)


def fixture(name: str) -> str:
    return (FIX / name).read_text()


@pytest.fixture
def shop_fetcher():
    html = "text/html; charset=utf-8"
    return FakeFetcher({
        "https://shop.test/": (200, html, fixture("home.html")),
        "https://shop.test/robots.txt": (200, "text/plain", fixture("robots.txt")),
        "https://shop.test/sitemap.xml": (200, "application/xml", fixture("sitemap.xml")),
        "https://shop.test/llms.txt": (200, "text/plain", fixture("llms.txt")),
        "https://shop.test/products/trail-tent": (200, html, fixture("product.html")),
        "https://shop.test/products/day-pack": (200, html, fixture("product_bare.html")),
        "https://shop.test/products/rain-jacket": (500, html, "<html>error</html>"),
        "https://shop.test/cart": (200, html, "<html><body><h1>Your cart</h1></body></html>"),
    })
