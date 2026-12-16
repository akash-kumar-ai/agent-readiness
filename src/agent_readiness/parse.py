"""HTML parsing helpers: visible text, JSON-LD, microdata, meta tags."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

try:  # lxml is faster but optional
    import lxml  # noqa: F401
    PARSER = "lxml"
except ImportError:  # pragma: no cover
    PARSER = "html.parser"

from .fetcher import Response

PRODUCT_URL_RE = re.compile(
    r"/(products?|p|item|items|dp|catalog/product|shop/p|buy)/[^/?#]+", re.I)
SERVICE_URL_RE = re.compile(r"/(services?|solutions?|treatments?|menu|pricing|plans?)(/|$)", re.I)
ASSET_RE = re.compile(r"\.(jpe?g|png|gif|webp|svg|pdf|zip|mp4|mp3|css|js|xml|gz|ico|woff2?)(\?|$)", re.I)


def make_soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html or "", PARSER)


def norm_type(t) -> list[str]:
    if t is None:
        return []
    if isinstance(t, str):
        t = [t]
    out = []
    for x in t:
        if isinstance(x, str):
            out.append(re.split(r"[/#:]", x.rstrip("/"))[-1])
    return out


def _load_json_lenient(raw: str):
    raw = raw.strip()
    raw = re.sub(r"^\s*<!--|-->\s*$", "", raw)
    raw = re.sub(r"^\s*//\s*<!\[CDATA\[|//\s*\]\]>\s*$", "", raw).strip()
    try:
        return json.loads(raw, strict=False)
    except ValueError:
        pass
    try:  # trailing commas are a common hand-written mistake
        return json.loads(re.sub(r",\s*([}\]])", r"\1", raw), strict=False)
    except ValueError:
        return None


def extract_jsonld(soup: BeautifulSoup) -> tuple[list[dict], int]:
    """Return (top-level nodes with @graph flattened, number of blocks that failed to parse)."""
    nodes, errors = [], 0
    for tag in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        data = _load_json_lenient(tag.string or tag.get_text() or "")
        if data is None:
            errors += 1
            continue
        stack = data if isinstance(data, list) else [data]
        for item in stack:
            if not isinstance(item, dict):
                continue
            if "@graph" in item and isinstance(item["@graph"], list):
                nodes.extend(n for n in item["@graph"] if isinstance(n, dict))
            else:
                nodes.append(item)
    return nodes, errors


def walk(obj):
    """Yield every dict nested anywhere inside obj."""
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk(v)


def extract_microdata(soup: BeautifulSoup) -> list[dict]:
    """Very small microdata reader: each itemscope -> {'@type': [...], '_props': set}."""
    items = []
    for el in soup.find_all(attrs={"itemscope": True}):
        itemtype = el.get("itemtype")
        if not itemtype:
            continue
        props = set()
        for d in el.find_all(attrs={"itemprop": True}):
            props.update(str(d.get("itemprop")).split())
        items.append({"@type": norm_type(str(itemtype).split()), "_props": props, "_source": "microdata"})
    return items


@dataclass
class Page:
    url: str
    response: Response
    html: str = ""
    text: str = ""
    word_count: int = 0
    title: str = ""
    meta_description: str = ""
    og: dict = field(default_factory=dict)
    jsonld: list = field(default_factory=list)
    jsonld_errors: int = 0
    microdata: list = field(default_factory=list)
    h1: int = 0
    h2: int = 0
    images: int = 0
    images_missing_alt: int = 0
    links: list = field(default_factory=list)
    feed_links: list = field(default_factory=list)
    js_root_empty: bool = False
    script_bytes: int = 0
    lang: str = ""
    needs_js_notice: bool = False

    @classmethod
    def from_response(cls, resp: Response) -> "Page":
        p = cls(url=resp.final_url or resp.url, response=resp, html=resp.text if resp.ok else "")
        if not p.html:
            return p
        soup = make_soup(p.html)
        p.jsonld, p.jsonld_errors = extract_jsonld(soup)
        p.microdata = extract_microdata(soup)
        html_tag = soup.find("html")
        p.lang = (html_tag.get("lang") or "").strip().lower() if html_tag else ""
        if soup.title and soup.title.string:
            p.title = soup.title.string.strip()
        md = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
        p.meta_description = (md.get("content") or "").strip() if md else ""
        for m in soup.find_all("meta", attrs={"property": re.compile(r"^og:", re.I)}):
            p.og[m.get("property").lower()] = (m.get("content") or "").strip()
        p.h1 = len(soup.find_all("h1"))
        p.h2 = len(soup.find_all("h2"))
        imgs = soup.find_all("img")
        p.images = len(imgs)
        p.images_missing_alt = sum(1 for i in imgs if i.get("alt") is None)
        base = p.url
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href.startswith(("mailto:", "tel:", "javascript:", "#")):
                p.links.append(href)
                continue
            p.links.append(urljoin(base, href).split("#")[0])
        for l in soup.find_all("link", href=True):
            rel = " ".join(l.get("rel") or []).lower()
            typ = (l.get("type") or "").lower()
            if "alternate" in rel and any(t in typ for t in ("rss", "atom", "json", "xml")):
                p.feed_links.append(urljoin(base, l["href"]))
        # Single-page-app shells: an empty mount point and little text.
        for sel in ("#root", "#app", "#__next", "#__nuxt", "[data-reactroot]"):
            el = soup.select_one(sel)
            if el is not None and len(el.get_text(strip=True)) < 50:
                p.js_root_empty = True
        p.script_bytes = sum(len(s.get_text() or "") for s in soup.find_all("script"))
        p.needs_js_notice = any(re.search(r"enable javascript|javascript (is )?(required|disabled)", n.get_text(), re.I)
                                for n in soup.find_all("noscript"))
        for t in soup(["script", "style", "noscript", "template", "svg", "iframe"]):
            t.decompose()
        p.text = re.sub(r"\s+", " ", soup.get_text(" ")).strip()
        p.word_count = len(p.text.split())
        return p

    @property
    def ok(self) -> bool:
        return bool(self.html)

    @property
    def js_dependent(self) -> bool:
        """Heuristic: the raw HTML is an app shell whose content arrives via JavaScript."""
        if not self.html:
            return False
        if self.js_root_empty and self.word_count < 200:
            return True
        script_heavy = self.script_bytes > 0.5 * len(self.html)
        return self.word_count < 80 and (script_heavy or self.needs_js_notice)

    def nodes_of_type(self, *types: str) -> list[dict]:
        want = {t.lower() for t in types}
        out = []
        for n in walk(self.jsonld):
            if want & {t.lower() for t in norm_type(n.get("@type"))}:
                out.append(n)
        for m in self.microdata:
            if want & {t.lower() for t in m["@type"]}:
                out.append(m)
        return out

    def all_types(self) -> set[str]:
        s = set()
        for n in walk(self.jsonld):
            s.update(norm_type(n.get("@type")))
        for m in self.microdata:
            s.update(m["@type"])
        return s


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower().rstrip(".")


def same_site(a: str, b: str) -> bool:
    return host_of(a).removeprefix("www.") == host_of(b).removeprefix("www.")


# Second-level labels under which registrations happen (co.uk, com.au...). A small built-in list keeps
# the tool dependency-free; it covers the common country-code patterns.
_SECOND_LEVEL = {"co", "com", "net", "org", "gov", "edu", "ac", "or", "ne", "go", "gob", "nic", "ltd", "plc",
                 "sch", "mil", "nom", "int", "info", "biz", "res", "gen", "firm", "ind"}


def registrable_domain(url_or_host: str) -> str:
    """Best-effort registrable domain: en.wikipedia.org -> wikipedia.org, www.shop.co.uk -> shop.co.uk."""
    host = host_of(url_or_host) if "/" in url_or_host else url_or_host.lower().rstrip(".")
    if re.fullmatch(r"[\d.]+|\[?[0-9a-f:]+\]?", host):
        return host
    labels = host.split(".")
    if len(labels) <= 2:
        return host
    if len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def same_registrable(a: str, b: str) -> bool:
    return registrable_domain(a) == registrable_domain(b)


# Paths that look like products by pattern but are listings/editorial (e.g. /blog/product/page/2).
NOT_PRODUCT_RE = re.compile(r"/(blogs?|news|docs?|documentation|press|tags?|categor(y|ies)|authors?|"
                            r"guides?|changelog|newsroom|stories|customers|case-studies)(/|$)|/page/\d+/?$", re.I)


def is_product_url(url: str) -> bool:
    path = urlparse(url).path
    return bool(PRODUCT_URL_RE.search(path)) and not NOT_PRODUCT_RE.search(path)


def is_service_url(url: str) -> bool:
    return bool(SERVICE_URL_RE.search(urlparse(url).path))
