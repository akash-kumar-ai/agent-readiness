# Changelog

## 0.1.1 - 2026-12-16

### Fixed
- **False shop detection.** Platform detection now uses technical fingerprints only (Shopify CDN assets,
  `Shopify.theme`, `x-shopid`/`powered-by` headers, a working `/products.json`; WooCommerce plugin assets,
  body classes and Store API; Magento static/version paths, and so on). Text that merely mentions a platform no
  longer counts, so SaaS sites such as stripe.com are no longer reported as WooCommerce shops.
- Commerce detection requires real shop evidence: Product/Offer schema (offers on SoftwareApplication, Service
  or Event schema do not count), a detected shop platform, an add-to-cart form/button, or a catalogue feed.
  Weak hints (product-like URLs, cart links) only give "uncertain", which is treated as not a shop. Product
  checks and the checkout layer are "not applicable" with an explanatory reason; `--commerce yes|no` still
  overrides. Listing URLs such as `/blog/product/page/2` are no longer treated as product pages.
- **Inner-page sampling.** When sitemaps give too few pages, links are collected from the homepage (same site,
  then the top three subdomains of the same registrable domain), redirects are followed, duplicates and
  homepage aliases are dropped, assets/login/legal pages are skipped, and the crawl goes one level deeper if
  needed. Shops sampled from links get a few real product pages swapped in. www.wikipedia.org now samples 6
  pages instead of 0.
- A bare domain that redirects to a checkout/account host (e.g. a headless shop's Shopify checkout domain) is
  scanned at its `www.` storefront instead.

### Added
- `commerce_status` (yes / uncertain / no) and `commerce_signals` in JSON output and reports.
