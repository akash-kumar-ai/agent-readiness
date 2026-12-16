"""Data classes for findings, layers and scan results."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

SEVERITY_MULT = {"high": 3, "medium": 2, "low": 1}

LAYERS = [
    # key, display name, weight in overall score, one-line description
    ("feed", "Feed presence", 15, "Can agents discover your catalogue in bulk (feeds, sitemaps, product APIs)?"),
    ("structured", "Structured data", 20, "Do pages describe products and the business in machine-readable schema.org?"),
    ("discovery", "Agent-discovery files", 20, "Do robots.txt, llms.txt, /.well-known and meta tags welcome and guide AI agents?"),
    ("access", "Programmatic access", 20, "Can agents fetch content without JavaScript, bot blocks or slow responses?"),
    ("content", "AI-native content", 15, "Do pages answer buying questions in plain, well-structured text?"),
    ("checkout", "Observed checkout", 10, "From public pages only: is there a path to buy that an agent can follow?"),
]
LAYER_NAMES = {k: n for k, n, _, _ in LAYERS}
LAYER_WEIGHTS = {k: w for k, _, w, _ in LAYERS}
LAYER_DESCRIPTIONS = {k: d for k, _, _, d in LAYERS}


@dataclass
class Finding:
    id: str
    layer: str
    title: str
    weight: float
    severity: str = "medium"           # high | medium | low
    score: float | None = None          # 0..1, None = not applicable / unknown
    summary: str = ""                   # what we observed, with counts
    evidence: list[str] = field(default_factory=list)
    guidance: str = ""                  # plain-language fix
    na_reason: str = ""                 # why score is None
    unknown: bool = False               # True when a network failure stopped the check

    @property
    def status(self) -> str:
        if self.score is None:
            return "unknown" if self.unknown else "n/a"
        if self.score >= 0.999:
            return "pass"
        if self.score <= 0.001:
            return "fail"
        return "partial"

    @property
    def is_issue(self) -> bool:
        return self.status in ("fail", "partial")

    @property
    def priority(self) -> float:
        if not self.is_issue:
            return 0.0
        return round(SEVERITY_MULT.get(self.severity, 1) * self.weight * (1 - self.score), 3)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status
        d["priority"] = self.priority
        return d


@dataclass
class LayerResult:
    key: str
    name: str
    findings: list[Finding] = field(default_factory=list)
    score: int | None = None
    status: str = ""
    note: str = ""

    @property
    def issues(self) -> int:
        return sum(1 for f in self.findings if f.is_issue)

    def compute(self) -> None:
        scored = [f for f in self.findings if f.score is not None]
        total_w = sum(f.weight for f in scored)
        if not scored or total_w == 0:
            self.score = None
            if any(f.unknown for f in self.findings):
                self.status = "could not reach"
            else:
                self.status = "not applicable"
            return
        self.score = round(100 * sum(f.weight * f.score for f in scored) / total_w)
        self.status = status_label(self.score)

    def to_dict(self) -> dict:
        return {"key": self.key, "name": self.name, "score": self.score, "status": self.status,
                "issues": self.issues, "note": self.note,
                "findings": [f.to_dict() for f in self.findings]}


def status_label(score: int | None) -> str:
    if score is None:
        return "could not reach"
    if score >= 80:
        return "strong"
    if score >= 60:
        return "good"
    if score >= 40:
        return "needs work"
    return "weak"


@dataclass
class ScanResult:
    url: str
    final_url: str
    scanned_at: str
    tool_version: str
    reachable: bool
    overall: int | None
    overall_status: str
    layers: list[LayerResult]
    pages_sampled: list[str]
    platform: str
    is_commerce: bool
    requests_made: int
    duration_s: float
    error: str = ""
    action_plan: list[dict] = field(default_factory=list)
    commerce_status: str = ""                 # yes | uncertain | no (empty for unreachable scans)
    commerce_signals: list[str] = field(default_factory=list)

    def layer(self, key: str) -> LayerResult | None:
        return next((l for l in self.layers if l.key == key), None)

    def findings(self) -> list[Finding]:
        return [f for l in self.layers for f in l.findings]

    def to_dict(self) -> dict:
        return {
            "url": self.url, "final_url": self.final_url, "scanned_at": self.scanned_at,
            "tool_version": self.tool_version, "reachable": self.reachable,
            "overall": self.overall, "overall_status": self.overall_status,
            "platform": self.platform, "is_commerce": self.is_commerce,
            "commerce_status": self.commerce_status or ("yes" if self.is_commerce else "no"),
            "commerce_signals": self.commerce_signals,
            "pages_sampled": self.pages_sampled, "requests_made": self.requests_made,
            "duration_s": self.duration_s, "error": self.error,
            "layers": [l.to_dict() for l in self.layers],
            "action_plan": self.action_plan,
        }
