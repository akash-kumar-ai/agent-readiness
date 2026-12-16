"""Layer 3 - Agent-discovery files (robots.txt AI rules, llms.txt, /.well-known, meta tags)."""
from __future__ import annotations

from ..models import Finding
from ..robots import AI_AGENTS, is_allowed, parse


def run(ctx) -> list[Finding]:
    from . import page_list
    L = "discovery"
    out: list[Finding] = []
    robots = ctx.robots

    # robots.txt present
    f = Finding("discovery.robots", L, "robots.txt is published", weight=1, severity="low",
                guidance="Publish /robots.txt as plain text. Even a permissive file lets agents confirm what they "
                         "may read and where your sitemap is.")
    if robots.network_error:
        f.unknown, f.na_reason = True, "robots.txt request failed."
    else:
        f.score = 1.0 if ctx.robots_text else 0.0
        f.summary = f"HTTP {robots.status}" + ("" if ctx.robots_text else " - no plain-text robots.txt.")
    out.append(f)

    groups = parse(ctx.robots_text)
    sample = [ctx.home.url] + [p.url for p in ctx.product_pages[:2]]
    blocked_retrieval, blocked_training, evidence = [], [], []
    for agent, (op, purpose, retrieval) in AI_AGENTS.items():
        denied = [u for u in sample if not is_allowed(groups, agent, u)[0]]
        label = is_allowed(groups, agent, ctx.home.url)[1]
        if denied:
            (blocked_retrieval if retrieval else blocked_training).append(agent)
            evidence.append(f"{agent} ({op}, {purpose}) BLOCKED by rules for '{label}' on: {page_list(denied, 3)}")
        else:
            evidence.append(f"{agent} ({op}) allowed (rules for '{label}')")
    retrieval_agents = [a for a, v in AI_AGENTS.items() if v[2]]
    training_agents = [a for a, v in AI_AGENTS.items() if not v[2]]
    if robots.network_error:
        out.append(Finding("discovery.ai_retrieval", L, "AI assistant / search agents may read the site",
                           weight=4, severity="high", unknown=True, na_reason="robots.txt request failed."))
    else:
        out.append(Finding(
            "discovery.ai_retrieval", L, "AI assistant / search agents may read the site", weight=4, severity="high",
            score=1 - len(blocked_retrieval) / len(retrieval_agents),
            summary=(f"{len(blocked_retrieval)} of {len(retrieval_agents)} assistant/search agents are blocked: "
                     + ", ".join(blocked_retrieval)) if blocked_retrieval else
                    f"All {len(retrieval_agents)} assistant/search agents checked are allowed by robots.txt.",
            evidence=[e for e in evidence if e.split(" ")[0] in retrieval_agents],
            guidance="Allow the agents that fetch pages on behalf of shoppers (OAI-SearchBot, ChatGPT-User, "
                     "Claude-User, Claude-SearchBot, PerplexityBot, Perplexity-User) unless you have a reason not to. "
                     "You can keep training crawlers blocked separately."))
        out.append(Finding(
            "discovery.ai_training", L, "AI training crawlers policy (informational)", weight=1, severity="low",
            score=1 - len(blocked_training) / len(training_agents),
            summary=(f"{len(blocked_training)} of {len(training_agents)} training crawlers/opt-out tokens are blocked: "
                     + ", ".join(blocked_training) + ". This is a legitimate policy choice; it mainly affects how "
                     "well models know your brand, not live shopping answers.") if blocked_training else
                    "No training crawlers blocked.",
            evidence=[e for e in evidence if e.split(" ")[0] in training_agents],
            guidance="Decide deliberately whether model-training crawlers (GPTBot, ClaudeBot, CCBot, Google-Extended, "
                     "Applebot-Extended) may use your content. Blocking them is fine; just make sure the rule does "
                     "not accidentally catch the assistant/search agents too."))

    # llms.txt
    llms = ctx.text_probe("/llms.txt")
    f = Finding("discovery.llms_txt", L, "llms.txt guides AI assistants", weight=2, severity="medium",
                guidance="Publish /llms.txt: a short Markdown file with your business name, a one-paragraph summary, "
                         "and links to your most important pages (categories, bestsellers, shipping, returns, "
                         "contact). Use only facts you already publish.")
    if llms:
        lines = len(llms.text.splitlines())
        f.score = 1.0 if llms.text.lstrip().startswith("#") or lines > 3 else 0.5
        f.summary = f"/llms.txt found ({lines} lines, {len(llms.text)} bytes)."
        f.evidence = [llms.text.strip().splitlines()[0][:120]]
    elif ctx.probe("/llms.txt").network_error:
        f.unknown, f.na_reason = True, "Request failed."
    else:
        f.score = 0.0
        f.summary = f"No /llms.txt (HTTP {ctx.probe('/llms.txt').status})."
    out.append(f)

    full = ctx.text_probe("/llms-full.txt")
    out.append(Finding("discovery.llms_full", L, "llms-full.txt offers full content", weight=0.5, severity="low",
                       score=1.0 if full else 0.0,
                       summary=(f"/llms-full.txt found ({len(full.text)} bytes)." if full else "No /llms-full.txt."),
                       guidance="Optionally publish /llms-full.txt with the full text of key pages (policies, "
                                "product category descriptions, FAQs) in Markdown."))

    # .well-known agent files
    found = []
    for path in ("/.well-known/ai-plugin.json", "/.well-known/mcp.json", "/.well-known/mcp",
                 "/.well-known/agent.json", "/.well-known/agent-card.json", "/.well-known/ucp"):
        r = ctx.probe(path)
        if r.json() is not None:
            found.append(f"{path} (JSON, HTTP {r.status})")
    out.append(Finding("discovery.well_known", L, "/.well-known agent manifests (MCP, agent card, plugin)",
                       weight=1, severity="low", score=1.0 if found else 0.0,
                       summary=(f"Found: {', '.join(found)}" if found else
                                "No ai-plugin.json, MCP manifest, agent card or UCP profile under /.well-known/."),
                       evidence=found,
                       guidance="If you offer an API or MCP server for agents, advertise it with a manifest under "
                                "/.well-known/ (e.g. an A2A agent card at /.well-known/agent-card.json or an MCP "
                                "server description). Skip this if you have no such API; it is an emerging standard."))

    sec = ctx.text_probe("/.well-known/security.txt")
    out.append(Finding("discovery.security_txt", L, "security.txt is published", weight=0.5, severity="low",
                       score=1.0 if sec and "contact:" in sec.text.lower() else 0.0,
                       summary="security.txt with Contact found." if sec and "contact:" in sec.text.lower()
                       else "No valid /.well-known/security.txt.",
                       guidance="Publish /.well-known/security.txt (RFC 9116) with a Contact: and Expires: line; it "
                                "is a trust signal for automated clients."))

    # meta descriptions / OpenGraph
    pages = ctx.all_pages
    no_desc = [p for p in pages if len(p.meta_description) < 30]
    out.append(Finding("discovery.meta_description", L, "Pages have meta descriptions", weight=1, severity="medium",
                       score=1 - len(no_desc) / len(pages),
                       summary=f"{len(pages) - len(no_desc)} of {len(pages)} pages have a meta description (>=30 chars).",
                       evidence=[f"Missing/too short on: {page_list(no_desc)}"] if no_desc else [],
                       guidance="Write a unique, factual meta description (120-160 characters) for each page "
                                "summarising what it offers."))
    no_og = [p for p in pages if not (p.og.get("og:title") and (p.og.get("og:image") or p.og.get("og:description")))]
    out.append(Finding("discovery.opengraph", L, "Pages have OpenGraph tags", weight=1, severity="low",
                       score=1 - len(no_og) / len(pages),
                       summary=f"{len(pages) - len(no_og)} of {len(pages)} pages have og:title plus og:image/description.",
                       evidence=[f"Missing on: {page_list(no_og)}"] if no_og else [],
                       guidance="Add og:title, og:description, og:image, og:url (and og:type=product with price tags "
                                "on product pages) so link previews and agents get a clean summary."))
    return out
