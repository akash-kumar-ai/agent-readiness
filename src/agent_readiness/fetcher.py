"""Polite HTTP fetching with a small cache, timeouts and a response-size cap."""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import requests

from . import USER_AGENT

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 (agent-readiness check)"
)
AGENT_UAS = {
    "ChatGPT-User": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; "
    "ChatGPT-User/1.0; +https://openai.com/bot (agent-readiness check)",
    "ClaudeBot": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; "
    "ClaudeBot/1.0; +claudebot@anthropic.com) (agent-readiness check)",
}


@dataclass
class Response:
    url: str
    final_url: str = ""
    status: int | None = None
    headers: dict = field(default_factory=dict)
    text: str = ""
    elapsed: float = 0.0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.status is not None and 200 <= self.status < 300

    @property
    def network_error(self) -> bool:
        """True when we never got an HTTP answer (DNS, timeout, TLS...)."""
        return self.status is None

    @property
    def content_type(self) -> str:
        for k, v in self.headers.items():
            if k.lower() == "content-type":
                return v.lower()
        return ""

    @property
    def looks_html(self) -> bool:
        head = self.text[:500].lstrip().lower()
        return "html" in self.content_type or head.startswith("<!doctype html") or head.startswith("<html")

    def json(self):
        if not self.ok:
            return None
        t = self.text.lstrip()
        if not t or t[0] not in "[{":
            return None
        try:
            return json.loads(t)
        except ValueError:
            return None


class Fetcher:
    def __init__(self, user_agent: str = USER_AGENT, timeout: float = 10.0,
                 max_bytes: int = 3_000_000, delay: float = 0.15, max_workers: int = 4):
        self.user_agent = user_agent
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.delay = delay
        self.max_workers = max_workers
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "en;q=0.9",
        })
        self._cache: dict[tuple[str, str], Response] = {}
        self._lock = threading.Lock()
        self.request_count = 0

    def get(self, url: str, user_agent: str | None = None, use_cache: bool = True) -> Response:
        key = (url, user_agent or "")
        if use_cache:
            with self._lock:
                if key in self._cache:
                    return self._cache[key]
        resp = self._do_get(url, user_agent)
        with self._lock:
            self._cache[key] = resp
            self.request_count += 1
        return resp

    def _do_get(self, url: str, user_agent: str | None) -> Response:
        if self.delay:
            time.sleep(self.delay)
        headers = {"User-Agent": user_agent} if user_agent else None
        start = time.monotonic()
        try:
            r = self.session.get(url, headers=headers, timeout=self.timeout,
                                 stream=True, allow_redirects=True)
            chunks, size = [], 0
            for chunk in r.iter_content(65536):
                chunks.append(chunk)
                size += len(chunk)
                if size >= self.max_bytes:
                    break
            r.close()
            raw = b"".join(chunks)
            enc = r.encoding if "charset" in r.headers.get("content-type", "").lower() else "utf-8"
            try:
                text = raw.decode(enc or "utf-8", errors="replace")
            except LookupError:
                text = raw.decode("utf-8", errors="replace")
            return Response(url=url, final_url=r.url, status=r.status_code,
                            headers=dict(r.headers), text=text,
                            elapsed=time.monotonic() - start)
        except requests.RequestException as exc:
            return Response(url=url, final_url=url, error=f"{type(exc).__name__}: {exc}"[:300],
                            elapsed=time.monotonic() - start)

    def get_many(self, urls: list[str]) -> dict[str, Response]:
        urls = list(dict.fromkeys(urls))
        with ThreadPoolExecutor(max_workers=self.max_workers) as ex:
            results = list(ex.map(self.get, urls))
        return dict(zip(urls, results))
