"""Layer 2 - Structured data (schema.org JSON-LD / microdata)."""
from __future__ import annotations

from ..models import Finding
from ..parse import norm_type

PRODUCT_FIELDS = [
    # key, label, weight, severity, guidance
    ("price", "price", 2, "high", "Add `offers.price` with the current selling price."),
    ("priceCurrency", "priceCurrency", 2, "high", "Add `offers.priceCurrency` as an ISO 4217 code (e.g. USD, GBP)."),
    ("availability", "availability", 2, "high", "Add `offers.availability` (e.g. https://schema.org/InStock) and keep it in sync with stock."),
    ("shippingDetails", "shippingDetails", 1.5, "medium", "Add `offers.shippingDetails` (OfferShippingDetails) with your real delivery cost, regions and transit times."),
    ("hasMerchantReturnPolicy", "hasMerchantReturnPolicy", 1.5, "medium", "Add `hasMerchantReturnPolicy` (MerchantReturnPolicy) on the offer or Organization with your real return window and method."),
    ("aggregateRating", "aggregateRating / review", 1, "low", "If you collect genuine reviews, expose them with `aggregateRating` (ratingValue, reviewCount). Never add ratings you do not have."),
    ("brand", "brand", 1, "low", "Add `brand` (Brand with a name) to each Product."),
    ("identifier", "GTIN / SKU / MPN", 1, "medium", "Add a product identifier: `gtin13`/`gtin` where you have barcodes, otherwise `sku` and `mpn`."),
]
ID_KEYS = ("gtin", "gtin8", "gtin12", "gtin13", "gtin14", "sku", "mpn", "isbn")


def _as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def product_fields(node: dict) -> set[str]:
    """Which of the PRODUCT_FIELDS a Product / ProductGroup node provides."""
    if node.get("_source") == "microdata":
        props = node["_props"]
        got = {k for k in ("price", "priceCurrency", "availability", "shippingDetails",
                           "hasMerchantReturnPolicy", "aggregateRating", "brand") if k in props}
        if "review" in props:
            got.add("aggregateRating")
        if any(k in props for k in ID_KEYS):
            got.add("identifier")
        if "lowPrice" in props:
            got.add("price")
        return got

    got: set[str] = set()
    candidates = [node] + [v for v in _as_list(node.get("hasVariant")) if isinstance(v, dict)]
    for n in candidates:
        if n.get("brand"):
            got.add("brand")
        if n.get("aggregateRating") or n.get("review"):
            got.add("aggregateRating")
        if n.get("hasMerchantReturnPolicy"):
            got.add("hasMerchantReturnPolicy")
        if n.get("shippingDetails"):
            got.add("shippingDetails")
        if any(n.get(k) for k in ID_KEYS):
            got.add("identifier")
        offers = []
        for o in _as_list(n.get("offers")):
            if isinstance(o, dict):
                offers.append(o)
                offers.extend(x for x in _as_list(o.get("offers")) if isinstance(x, dict))
        for o in offers:
            specs = [s for s in _as_list(o.get("priceSpecification")) if isinstance(s, dict)]
            if any(o.get(k) not in (None, "") for k in ("price", "lowPrice", "highPrice")) or \
                    any(s.get("price") not in (None, "") for s in specs):
                got.add("price")
            if o.get("priceCurrency") or any(s.get("priceCurrency") for s in specs):
                got.add("priceCurrency")
            if o.get("availability"):
                got.add("availability")
            if o.get("shippingDetails"):
                got.add("shippingDetails")
            if o.get("hasMerchantReturnPolicy"):
                got.add("hasMerchantReturnPolicy")
            if any(o.get(k) for k in ID_KEYS):
                got.add("identifier")
    return got


def page_product_fields(page) -> set[str] | None:
    nodes = page.nodes_of_type("Product", "ProductGroup")
    if not nodes:
        return None
    got: set[str] = set()
    for n in nodes:
        got |= product_fields(n)
    # Ratings published in a separate block that points at the product (itemReviewed) still describe it.
    if "aggregateRating" not in got:
        from ..parse import walk
        for n in walk(page.jsonld):
            types = norm_type(n.get("@type"))
            if ("AggregateRating" in types or "Review" in types) and isinstance(n.get("itemReviewed"), dict) and \
                    set(norm_type(n["itemReviewed"].get("@type"))) & {"Product", "ProductGroup"}:
                got.add("aggregateRating")
                break
    return got


ORG_TYPES = ("Organization", "Corporation", "LocalBusiness", "OnlineStore", "OnlineBusiness", "Store",
             "Restaurant", "ProfessionalService", "MedicalBusiness", "HomeAndConstructionBusiness",
             "AutomotiveBusiness", "FoodEstablishment", "HealthAndBeautyBusiness", "LegalService",
             "ClothingStore", "Dentist", "Physician", "LodgingBusiness", "SportsActivityLocation")
LOCAL_TYPES = set(ORG_TYPES) - {"Organization", "Corporation", "OnlineStore", "OnlineBusiness"}


def run(ctx) -> list[Finding]:
    from . import page_list
    L = "structured"
    out: list[Finding] = []
    pages = ctx.all_pages

    # Invalid JSON-LD anywhere
    bad = [p for p in pages if p.jsonld_errors]
    if bad:
        out.append(Finding("structured.invalid_jsonld", L, "JSON-LD blocks parse correctly", weight=1,
                           severity="medium", score=1 - len(bad) / len(pages),
                           summary=f"{len(bad)} of {len(pages)} pages contain JSON-LD that is not valid JSON.",
                           evidence=[f"{p.url}: {p.jsonld_errors} invalid block(s)" for p in bad[:5]],
                           guidance="Fix the syntax of the JSON-LD script blocks (validate with a JSON linter or "
                                    "the Schema.org validator); agents silently ignore invalid blocks."))

    # Any structured data at all
    with_any = [p for p in pages if p.all_types()]
    types = sorted({t for p in pages for t in p.all_types()})
    out.append(Finding("structured.any", L, "Pages carry schema.org structured data", weight=2, severity="high",
                       score=len(with_any) / len(pages),
                       summary=f"{len(with_any)} of {len(pages)} sampled pages have JSON-LD or microdata.",
                       evidence=[f"Types seen: {', '.join(types[:20]) or 'none'}"],
                       guidance="Add schema.org JSON-LD to every page type: Organization/WebSite on the homepage, "
                                "Product + Offer on product pages (shops), SoftwareApplication for software "
                                "products, Article for editorial pages, FAQPage where you answer questions."))

    # Product schema checks
    prod_pages = ctx.product_pages
    if ctx.is_commerce:
        if not prod_pages:
            out.append(Finding("structured.product", L, "Product pages have Product schema", weight=3,
                               severity="high", score=0.0,
                               summary="Commerce signals found but no product pages could be sampled, so no "
                                       "Product schema was observed.",
                               guidance="Make product pages discoverable (sitemap + internal links) and add Product "
                                        "JSON-LD with an Offer to each."))
        else:
            per_page = {p.url: page_product_fields(p) for p in prod_pages}
            with_schema = [u for u, v in per_page.items() if v is not None]
            missing = [u for u, v in per_page.items() if v is None]
            n = len(prod_pages)
            out.append(Finding("structured.product", L, "Product pages have Product schema", weight=3,
                               severity="high", score=len(with_schema) / n,
                               summary=f"{len(with_schema)} of {n} sampled product pages have Product/ProductGroup schema.",
                               evidence=([f"Missing on: {page_list(missing)}"] if missing else []) +
                                        ([f"Present on: {page_list(with_schema, 3)}"] if with_schema else []),
                               guidance="Add Product JSON-LD (name, description, image, brand, sku/gtin, offers) "
                                        "to every product page, generated from your catalogue data."))
            org_returns = any(n.get("hasMerchantReturnPolicy") for p in pages
                              for n in p.nodes_of_type(*ORG_TYPES) if isinstance(n, dict))
            for key, label, w, sev, guide in PRODUCT_FIELDS:
                lacking = [u for u, v in per_page.items() if not v or key not in v]
                have = n - len(lacking)
                score = have / n
                summary = f"{n - len(lacking)} of {n} sampled product pages declare {label}; {len(lacking)} missing."
                if key == "hasMerchantReturnPolicy" and org_returns and lacking:
                    score = max(score, 0.75)
                    summary += " (An Organization-level return policy was found, which partly covers this.)"
                out.append(Finding(f"structured.product.{key}", L, f"Product schema includes {label}", weight=w,
                                   severity=sev, score=score, summary=summary,
                                   evidence=[f"Missing on: {page_list(lacking)}"] if lacking else [],
                                   guidance=guide))
    else:
        out.append(Finding("structured.product", L, "Product pages have Product schema", weight=3,
                           na_reason=ctx.commerce_na_reason))

    # Organization / LocalBusiness
    orgs = [(p, n) for p in pages for n in p.nodes_of_type(*ORG_TYPES)]
    f = Finding("structured.organization", L, "Business identity is declared (Organization / LocalBusiness)",
                weight=2, severity="medium",
                guidance="Add Organization (or the most specific LocalBusiness type) JSON-LD on the homepage with "
                         "name, url, logo, sameAs (social profiles), contactPoint/telephone and address.")
    if orgs:
        f.score = 1.0
        f.summary = f"Found on {len({p.url for p, _ in orgs})} page(s): " + \
            ", ".join(sorted({t for _, n in orgs for t in (norm_type(n.get('@type')) if '_props' not in n else n['@type'])}))
    else:
        f.score = 0.0
        f.summary = "No Organization or LocalBusiness schema on the sampled pages."
    out.append(f)

    def has(n, *keys):
        if "_props" in n:
            return any(k in n["_props"] for k in keys)
        return any(n.get(k) for k in keys)

    if orgs:
        addr = any(has(n, "address") for _, n in orgs)
        phone = any(has(n, "telephone", "contactPoint", "email") for _, n in orgs)
        sc = (addr + phone) / 2
        out.append(Finding("structured.org_contact", L, "Business schema includes address and contact", weight=1,
                           severity="low", score=sc,
                           summary=f"address: {'yes' if addr else 'no'}; telephone/contactPoint/email: {'yes' if phone else 'no'}.",
                           guidance="Add `address` (PostalAddress) and `telephone` or a `contactPoint` to the "
                                    "Organization/LocalBusiness block, using your real published details."))
        locals_ = [n for _, n in orgs if set(n["@type"] if "_props" in n else norm_type(n.get("@type"))) & LOCAL_TYPES]
        if locals_:
            hours = any(has(n, "openingHours", "openingHoursSpecification") for n in locals_)
            out.append(Finding("structured.opening_hours", L, "LocalBusiness schema includes opening hours",
                               weight=1, severity="low", score=1.0 if hours else 0.0,
                               summary="openingHours present." if hours else "LocalBusiness found without openingHours.",
                               guidance="Add `openingHoursSpecification` with your real hours, including holiday changes."))
    return out
