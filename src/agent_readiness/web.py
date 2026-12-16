"""Minimal single-page web UI (Flask)."""
from __future__ import annotations

import ipaddress
import socket
from html import escape
from urllib.parse import urlparse

from flask import Flask, jsonify, request

from . import report
from .scanner import scan

FORM = """<h1>Agent readiness</h1>
<p class='muted'>How easily can AI assistants and shopping agents find, read and buy from a website?
Reads public pages only; never purchases.</p>
<form method='get' action='/' style='display:flex;gap:8px;margin:16px 0'>
<input name='url' value='{url}' placeholder='https://yourshop.com' required
 style='flex:1;padding:10px;font-size:16px;border:1px solid #ccd;border-radius:8px'>
<input name='pages' type='number' min='1' max='25' value='{pages}' title='pages to sample'
 style='width:80px;padding:10px;border:1px solid #ccd;border-radius:8px'>
<button style='padding:10px 18px;font-size:16px;border-radius:8px;border:0;background:#1a56b8;color:#fff'
 onclick="this.textContent='Scanning… (up to a minute)'">Scan</button></form>"""


def is_public_url(url: str) -> bool:
    """Refuse loopback/private targets so a hosted copy cannot be used to probe internal networks."""
    host = urlparse(url if "://" in url else "https://" + url).hostname
    if not host:
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return True  # let the scan report it as unreachable
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


def create_app(allow_private: bool = False) -> Flask:
    app = Flask(__name__)

    @app.get("/")
    def index():
        url = (request.args.get("url") or "").strip()
        pages = min(25, max(1, int(request.args.get("pages") or 10)))
        body = FORM.format(url=escape(url), pages=pages)
        if url and not allow_private and not is_public_url(url):
            body += "<p class='weak'>That address points to a private or local network and was not scanned.</p>"
        elif url:
            d = scan(url, pages=pages).to_dict()
            body += report.to_html_fragment(d)
        return report.page_shell("Agent readiness", body)

    @app.get("/api/scan")
    def api_scan():
        url = (request.args.get("url") or "").strip()
        if not url:
            return jsonify({"error": "missing ?url="}), 400
        if not allow_private and not is_public_url(url):
            return jsonify({"error": "private or local addresses are not scanned"}), 400
        pages = min(25, max(1, int(request.args.get("pages") or 10)))
        return jsonify(scan(url, pages=pages).to_dict())

    return app
