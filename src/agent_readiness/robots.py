"""Minimal RFC 9309 robots.txt evaluation (longest match wins, Allow wins ties, * and $ wildcards)."""
from __future__ import annotations

import re
from urllib.parse import urlparse

AI_AGENTS = {
    # token: (operator, purpose, retrieval?)  retrieval agents fetch pages to answer users / shop;
    # training crawlers collect data for model training (blocking them is a legitimate policy choice).
    "OAI-SearchBot": ("OpenAI", "ChatGPT search results", True),
    "ChatGPT-User": ("OpenAI", "ChatGPT browsing / agent actions for a user", True),
    "GPTBot": ("OpenAI", "model training", False),
    "Claude-User": ("Anthropic", "Claude fetching pages for a user", True),
    "Claude-SearchBot": ("Anthropic", "Claude search results", True),
    "ClaudeBot": ("Anthropic", "model training", False),
    "PerplexityBot": ("Perplexity", "Perplexity search index", True),
    "Perplexity-User": ("Perplexity", "Perplexity fetching pages for a user", True),
    "Google-Extended": ("Google", "Gemini training/grounding opt-out token", False),
    "Applebot-Extended": ("Apple", "Apple Intelligence training opt-out token", False),
    "CCBot": ("Common Crawl", "open web crawl used for training", False),
}


def parse(text: str) -> list[tuple[list[str], list[tuple[bool, str]]]]:
    groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
    agents: list[str] = []
    rules: list[tuple[bool, str]] = []
    last_was_agent = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, val = (s.strip() for s in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if not last_was_agent and (agents or rules):
                groups.append((agents, rules))
                agents, rules = [], []
            agents.append(val.lower())
            last_was_agent = True
        elif key in ("allow", "disallow"):
            last_was_agent = False
            if agents:
                if key == "disallow" and val == "":
                    continue  # empty Disallow = allow everything
                rules.append((key == "allow", val))
        else:
            last_was_agent = False if key not in ("sitemap",) else last_was_agent
    if agents:
        groups.append((agents, rules))
    return groups


def _pattern(path: str) -> re.Pattern:
    anchored = path.endswith("$")
    p = re.escape(path.rstrip("$")).replace(r"\*", ".*")
    return re.compile("^" + p + ("$" if anchored else ""))


def rules_for(groups, agent: str) -> tuple[list[tuple[bool, str]], str]:
    token = agent.lower()
    specific = [r for a, rs in groups for r in rs if token in a]
    if any(token in a for a, _ in groups):
        return specific, agent
    return [r for a, rs in groups for r in rs if "*" in a], "*"


def is_allowed(groups, agent: str, url: str) -> tuple[bool, str]:
    """Return (allowed, matched_group_label)."""
    u = urlparse(url)
    path = (u.path or "/") + (("?" + u.query) if u.query else "")
    rules, label = rules_for(groups, agent)
    best_len, best_allow = -1, True
    for allow, rpath in rules:
        if not rpath:
            continue
        if _pattern(rpath).match(path):
            ln = len(rpath)
            if ln > best_len or (ln == best_len and allow):
                best_len, best_allow = ln, allow
    return best_allow, label
