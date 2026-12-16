"""Layer 6 - Observed checkout. Public information only: we never add to cart or purchase."""
from __future__ import annotations

import re

from ..models import Finding

ADD_TO_CART_RE = re.compile(r"\b(add to (cart|bag|basket|trolley)|buy now|buy it now|add to order|purchase)\b", re.I)
CART_FORM_RE = re.compile(r"action=[\"'][^\"']*(/cart/add|add-to-cart|addtocart|/basket/add)", re.I)
GUEST_RE = re.compile(r"guest checkout|checkout as (a )?guest|continue as (a )?guest|no account (needed|required)", re.I)
PAYMENT_NAMES = {
    "Visa": r"\bvisa\b", "Mastercard": r"master ?card", "American Express": r"american express|\bamex\b",
    "PayPal": r"paypal", "Apple Pay": r"apple ?pay", "Google Pay": r"google ?pay|\bgpay\b",
    "Shop Pay": r"shop ?pay", "Klarna": r"klarna", "Afterpay/Clearpay": r"afterpay|clearpay",
    "Affirm": r"\baffirm\b", "Amazon Pay": r"amazon ?pay", "Stripe Link": r"stripe link|link\.com",
}
AGENTIC_MARKERS = {
    "Agentic Commerce Protocol (ACP)": r"agentic[ -]commerce|agentic_commerce|\bacp[-_ ]?(checkout|protocol)",
    "Universal Commerce Protocol (UCP)": r"universal commerce protocol|/\.well-known/ucp",
    "Agent Payments Protocol (AP2)": r"\bap2\b|agent payments protocol",
    "Shopify checkout": r"cdn\.shopify\.com|shopify\.com/checkouts|Shopify\.checkout",
    "Stripe": r"js\.stripe\.com|stripe\.com/v3",
    "Apple Pay (on-page)": r"ApplePaySession|apple-pay-button",
    "Google Pay (on-page)": r"pay\.google\.com|google-pay-button",
    "PayPal SDK": r"paypal\.com/sdk",
}


def run(ctx) -> list[Finding]:
    from . import page_list
    L = "checkout"
    if not ctx.is_commerce:
        return [Finding("checkout.na", L, "Observed checkout", weight=1,
                        na_reason="No commerce signals detected, so checkout was not assessed.")]
    out: list[Finding] = []
    pages = ctx.all_pages
    prod = ctx.product_pages

    # Cart reachable
    cart = ctx.probe("/cart")
    cart_links = sorted({l for p in pages for l in p.links if re.search(r"/(cart|basket|bag)(\b|/|$)", l, re.I)
                         and l.startswith("http")})
    sc = 1.0 if cart.ok else (0.6 if cart_links else 0.0)
    out.append(Finding("checkout.cart", L, "Cart page is reachable", weight=2, severity="high", score=sc,
                       summary=(f"/cart returned HTTP {cart.status}." if cart.status else "/cart request failed.")
                               + (f" {len(cart_links)} cart link(s) on sampled pages." if cart_links else ""),
                       evidence=[f"Cart link: {l}" for l in cart_links[:3]],
                       guidance="Keep a stable, crawlable cart URL (e.g. /cart) that loads for any visitor and "
                                "does not require JavaScript to show its contents."))

    # Add to cart on product pages
    if prod:
        no_atc = [p for p in prod if not (ADD_TO_CART_RE.search(p.text) or CART_FORM_RE.search(p.html))]
        out.append(Finding("checkout.add_to_cart", L, "Product pages expose an add-to-cart action", weight=2,
                           severity="high", score=1 - len(no_atc) / len(prod),
                           summary=f"{len(prod) - len(no_atc)} of {len(prod)} product pages have an add-to-cart "
                                   f"button or form in raw HTML.",
                           evidence=[f"Not found on: {page_list(no_atc)}"] if no_atc else [],
                           guidance="Render the add-to-cart control as a real HTML <form>/<button> with a clear "
                                    "label, so agents can identify how to buy."))

    # Checkout reachable (public)
    co = ctx.probe("/checkout")
    co_links = any(re.search(r"/checkout", l, re.I) for p in pages for l in p.links)
    out.append(Finding("checkout.checkout_path", L, "Checkout path is discoverable", weight=1, severity="medium",
                       score=1.0 if (co.status and co.status < 500 and co.status != 404) or co_links else 0.0,
                       summary=f"/checkout returned HTTP {co.status or co.error}"
                               + ("; checkout links present." if co_links else "."),
                       guidance="Use a predictable checkout URL reachable from the cart."))

    # Guest checkout hints
    blob_text = " ".join(p.text for p in pages) + " " + (cart.text if cart.ok else "")
    guest = bool(GUEST_RE.search(blob_text))
    out.append(Finding("checkout.guest", L, "Guest checkout is mentioned", weight=0.5, severity="low",
                       score=1.0 if guest else 0.0,
                       summary="Guest checkout wording found." if guest else
                               "No public mention of guest checkout (it may still exist; we cannot see behind the cart).",
                       guidance="If you allow checkout without an account, say so on the cart page and in your FAQ."))

    # Payment methods mentioned
    blob_html = " ".join(p.html[:500000] for p in pages)
    pay = [n for n, rx in PAYMENT_NAMES.items() if re.search(rx, blob_text, re.I) or re.search(rx, blob_html, re.I)]
    out.append(Finding("checkout.payments", L, "Payment methods are stated", weight=1, severity="medium",
                       score=min(1.0, len(pay) / 2),
                       summary=("Mentioned: " + ", ".join(pay)) if pay else "No payment methods mentioned on sampled pages.",
                       guidance="List accepted payment methods as text (footer or FAQ), not only as logo images."))

    # Agentic-checkout signals
    sig = [n for n, rx in AGENTIC_MARKERS.items() if re.search(rx, blob_html, re.I)]
    if ctx.probe("/.well-known/ucp").json() is not None:
        sig.append("UCP profile at /.well-known/ucp")
    strong = [s for s in sig if any(k in s for k in ("ACP", "UCP", "AP2"))]
    sc = 1.0 if strong else (0.6 if sig else 0.0)
    out.append(Finding("checkout.agentic", L, "Agent-ready checkout signals", weight=1.5, severity="medium", score=sc,
                       summary=("Signals: " + ", ".join(sig)) if sig else
                               "No agentic-commerce protocol, wallet or hosted-checkout markers found.",
                       evidence=sig,
                       guidance="Agent checkouts currently run through protocols such as OpenAI's Agentic Commerce "
                                "Protocol (via Stripe/Shopify), Google's Universal Commerce Protocol / AP2, and "
                                "wallets like Apple Pay / Google Pay. Ask your platform or payment provider which "
                                "of these you can enable."))
    return out
