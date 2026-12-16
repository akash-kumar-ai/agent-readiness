"""Layer 5 - AI-native content."""
from __future__ import annotations

import re

from ..models import Finding

PRICE_RE = re.compile(r"([$€£¥₹]|\b(USD|EUR|GBP|CAD|AUD|INR|JPY|NZD|CHF|SEK|Rs\.?)\b)\s?\d[\d,.]*|\d[\d,.]*\s?(€|kr|USD|EUR|GBP)", re.I)
DELIVERY_RE = re.compile(r"\b(shipping|delivery|deliver(ed|s)?|dispatch(ed)?|ships? (in|within|free)|free shipping)\b", re.I)
RETURNS_RE = re.compile(r"\b(returns?|refunds?|exchanges?|money[- ]back)\b", re.I)
SPEC_RE = re.compile(r"\b(size|sizing|size guide|fit|material|materials|made (of|from)|dimensions?|weight|"
                     r"ingredients|specifications?|specs|care instructions|fabric|capacity|compatib\w+)\b", re.I)
FAQ_RE = re.compile(r"\b(faq|frequently asked|questions?)\b", re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE_RE = re.compile(r"(\+?\d[\d\s().-]{7,}\d)")


def run(ctx) -> list[Finding]:
    from . import page_list
    L = "content"
    out: list[Finding] = []
    pages = ctx.all_pages
    targets = ctx.product_pages if ctx.is_commerce and ctx.product_pages else pages
    tlabel = "product pages" if targets is not pages else "pages"
    n = len(targets)

    def coverage(fid, title, regex, weight, sev, guidance, commerce_only=False):
        if commerce_only and not ctx.is_commerce:
            out.append(Finding(fid, L, title, weight=weight, severity=sev, na_reason="No commerce signals detected."))
            return
        lacking = [p for p in targets if not regex.search(p.text)]
        out.append(Finding(fid, L, title, weight=weight, severity=sev, score=1 - len(lacking) / n,
                           summary=f"{n - len(lacking)} of {n} sampled {tlabel} mention this in visible text; "
                                   f"{len(lacking)} do not.",
                           evidence=[f"Not found on: {page_list(lacking)}"] if lacking else [],
                           guidance=guidance))

    coverage("content.price_visible", "Price is visible in page text", PRICE_RE, 2, "high",
             "Show the price as text in the HTML (not only in an image or loaded by JavaScript), with currency.",
             commerce_only=True)
    coverage("content.delivery", "Delivery / shipping information is on the page", DELIVERY_RE, 2, "high",
             "State delivery cost, regions and typical timing on (or linked plainly from) each product page, "
             "using your real policy.", commerce_only=True)
    coverage("content.returns", "Returns information is on the page", RETURNS_RE, 1.5, "medium",
             "State the return window and how returns work on each product page, or link clearly to the policy.",
             commerce_only=True)
    coverage("content.specs", "Sizes, materials or specifications are described", SPEC_RE, 1, "medium",
             "Add the details shoppers ask about: sizes/fit, materials, dimensions, compatibility, care - as text, "
             "ideally as a short spec list.", commerce_only=True)

    # FAQ
    faq_schema = [p for p in pages if p.nodes_of_type("FAQPage", "Question")]
    faq_text = [p for p in pages if FAQ_RE.search(p.text) and "?" in p.text]
    faq_link = any(re.search(r"faq|help|support", l, re.I) for l in ctx.home.links)
    sc = 1.0 if faq_schema else (0.6 if faq_text or faq_link else 0.0)
    out.append(Finding("content.faq", L, "Common questions are answered (FAQ / FAQPage schema)", weight=1.5,
                       severity="medium", score=sc,
                       summary=(f"FAQPage/Question schema on {len(faq_schema)} page(s)." if faq_schema else
                                "FAQ/help content found but no FAQPage schema." if sc else
                                "No FAQ content or FAQPage schema found."),
                       evidence=[f"FAQ schema on: {page_list(faq_schema, 3)}"] if faq_schema else [],
                       guidance="Answer the real questions customers ask (delivery, returns, sizing, warranty) in a "
                                "visible FAQ and mark it up with FAQPage schema. Use only your actual policies."))

    # Headings
    bad_h = [p for p in pages if p.h1 != 1 or p.h2 == 0]
    out.append(Finding("content.headings", L, "Pages have a clear heading structure", weight=1, severity="low",
                       score=1 - len(bad_h) / len(pages),
                       summary=f"{len(pages) - len(bad_h)} of {len(pages)} pages have exactly one H1 and at least one H2.",
                       evidence=[f"{p.url}: {p.h1} H1, {p.h2} H2" for p in bad_h[:5]],
                       guidance="Use one H1 naming the page's subject and H2 sections (Description, Details, "
                                "Delivery & returns, FAQ) so agents can navigate the content."))

    # Word count
    thin = [p for p in targets if p.word_count < 150]
    out.append(Finding("content.word_count", L, "Pages have enough descriptive text", weight=1, severity="medium",
                       score=1 - len(thin) / n,
                       summary=f"{n - len(thin)} of {n} sampled {tlabel} have 150+ words of visible text.",
                       evidence=[f"{p.url}: {p.word_count} words" for p in thin[:5]],
                       guidance="Write a factual description of each product/service: what it is, who it is for, "
                                "key details. Avoid filler; agents quote specifics."))

    # Alt text
    total = sum(p.images for p in pages)
    missing = sum(p.images_missing_alt for p in pages)
    if total:
        cov = 1 - missing / total
        out.append(Finding("content.alt_text", L, "Images have alt text", weight=1, severity="low",
                           score=1.0 if cov >= 0.9 else cov,
                           summary=f"{total - missing} of {total} images have an alt attribute ({cov:.0%}).",
                           evidence=[f"{p.url}: {p.images_missing_alt} of {p.images} missing alt"
                                     for p in pages if p.images_missing_alt][:5],
                           guidance="Give every meaningful image a short descriptive alt (product, colour, angle); "
                                    "use alt=\"\" for purely decorative images."))

    # Contact info
    home_txt = " ".join(p.text for p in pages[:3])
    signals = []
    if any(l.startswith("mailto:") for p in pages for l in p.links) or EMAIL_RE.search(home_txt):
        signals.append("email")
    if any(l.startswith("tel:") for p in pages for l in p.links) or PHONE_RE.search(home_txt):
        signals.append("phone")
    if any(re.search(r"/(contact|support|help|customer-service)", l, re.I) for l in ctx.home.links):
        signals.append("contact page link")
    out.append(Finding("content.contact", L, "Clear contact information", weight=1, severity="medium",
                       score=min(1.0, len(signals) / 2),
                       summary=("Found: " + ", ".join(signals)) if signals else "No email, phone or contact page link found.",
                       guidance="Link a contact page from every page and show a real email and/or phone number as text."))
    return out
