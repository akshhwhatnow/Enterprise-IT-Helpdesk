"""Deterministic IT ticket categorization, priority assignment, and channel routing."""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

CATEGORIES: Tuple[str, ...] = ("Password", "Network", "Software", "Billing", "Other")
PRIORITIES: Tuple[str, ...] = ("High", "Medium", "Low")

CHANNEL_MAP: Dict[str, str] = {
    "Network": "network-ops",
    "Password": "access-password",
    "Billing": "billing-software",
    "Software": "billing-software",
    "Other": "it-help",
}

CHANNELS: Tuple[Dict[str, str], ...] = (
    {
        "id": "it-help",
        "name": "it-help",
        "description": "General IT support and issue intake",
    },
    {
        "id": "network-ops",
        "name": "network-ops",
        "description": "Network-related issues and outages",
    },
    {
        "id": "access-password",
        "name": "access-password",
        "description": "Password and account access issues",
    },
    {
        "id": "billing-software",
        "name": "billing-software",
        "description": "Billing and software-related issues",
    },
)

# Precedence order for tie-breaking when multiple categories score equally.
CATEGORY_PRECEDENCE: Tuple[str, ...] = ("Password", "Network", "Billing", "Software", "Other")

# Weighted keyword phrases per category (higher weight = stronger signal).
CATEGORY_RULES: Dict[str, Tuple[Tuple[str, int], ...]] = {
    "Password": (
        ("account locked", 4),
        ("locked out", 4),
        ("password reset", 4),
        ("forgot password", 4),
        ("cannot login", 3),
        ("can't login", 3),
        ("cannot log in", 3),
        ("can't log in", 3),
        ("access denied", 3),
        ("password", 3),
        ("authentication", 3),
        ("login", 2),
        ("log in", 2),
        ("sign in", 2),
        ("signin", 2),
        ("reset", 2),
        ("mfa", 2),
        ("2fa", 2),
        ("sso", 2),
        ("credentials", 2),
        ("passcode", 2),
        ("unlock", 2),
        ("auth", 2),
    ),
    "Network": (
        ("entire network down", 4),
        ("network down", 4),
        ("network outage", 4),
        ("wi-fi", 3),
        ("wifi", 3),
        ("vpn", 3),
        ("connectivity", 3),
        ("internet", 3),
        ("router", 3),
        ("network", 3),
        ("ethernet", 3),
        ("firewall", 3),
        ("packet loss", 3),
        ("connection", 2),
        ("dns", 2),
        ("bandwidth", 2),
        ("latency", 2),
        ("proxy", 2),
        ("switch", 2),
        ("lan", 2),
        ("wan", 2),
    ),
    "Billing": (
        ("credit card", 3),
        ("purchase order", 3),
        ("billing", 3),
        ("invoice", 3),
        ("payment", 3),
        ("subscription", 3),
        ("overcharge", 3),
        ("refund", 3),
        ("charge", 2),
        ("charged", 2),
        ("receipt", 2),
        ("renewal", 2),
        ("expense", 2),
    ),
    "Software": (
        ("app crash", 4),
        ("keeps crashing", 4),
        ("application", 3),
        ("software", 3),
        ("installation", 3),
        ("install", 2),
        ("update", 2),
        ("error", 2),
        ("crash", 3),
        ("crashes", 3),
        ("crashing", 3),
        ("bug", 2),
        ("freeze", 2),
        ("freezing", 2),
        ("driver", 2),
        ("plugin", 2),
        ("desktop", 2),
        ("outlook", 2),
        ("excel", 2),
        ("teams", 2),
        ("slack", 2),
        ("jira", 2),
        ("zoom", 2),
        ("figma", 2),
        ("browser", 2),
        ("app", 2),
    ),
}

HIGH_PRIORITY_KEYWORDS: Tuple[str, ...] = (
    "outage",
    "critical",
    "critical failure",
    "entire network down",
    "network down",
    "system-wide",
    "system wide",
    "business disruption",
    "production down",
    "urgent",
    "security breach",
    "security incident",
    "unauthorized access",
    "breach",
    "compromised",
    "ransomware",
    "phishing",
    "all users",
    "everyone",
    "company-wide",
    "company wide",
    "completely down",
    "emergency",
    "sev1",
    "p1",
    "data loss",
)

MEDIUM_PRIORITY_KEYWORDS: Tuple[str, ...] = (
    "repeated",
    "repeatedly",
    "intermittent",
    "intermittently",
    "recurring",
    "keeps dropping",
    "dropping",
    "keeps crashing",
    "crashing",
    "crashes",
    "crash",
    "degraded",
    "unstable",
    "slow",
    "timeout",
    "disconnecting",
    "error",
    "errors",
    "failing",
    "failed",
    "unable to",
    "cannot",
    "can't",
    "blocked",
    "not working",
    "stuck",
    "frozen",
    "freeze",
    "account locked",
    "locked out",
    "locked",
    "duplicate charge",
    "overcharge",
)


def _compile_pattern(term: str) -> re.Pattern[str]:
    escaped = re.escape(term.lower())
    return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", re.IGNORECASE)


_COMPILED_CATEGORY_RULES: Dict[str, List[Tuple[re.Pattern[str], int, str]]] = {
    category: [(_compile_pattern(term), weight, term) for term, weight in terms]
    for category, terms in CATEGORY_RULES.items()
}
_COMPILED_HIGH_RULES: List[Tuple[re.Pattern[str], str]] = [
    (_compile_pattern(term), term) for term in HIGH_PRIORITY_KEYWORDS
]
_COMPILED_MEDIUM_RULES: List[Tuple[re.Pattern[str], str]] = [
    (_compile_pattern(term), term) for term in MEDIUM_PRIORITY_KEYWORDS
]


def classify_category(description: str) -> str:
    """Classify an IT issue description into one of the five canonical categories."""
    text = (description or "").strip()
    if not text:
        return "Other"

    scores: Dict[str, int] = {cat: 0 for cat in CATEGORY_PRECEDENCE}
    for category, patterns in _COMPILED_CATEGORY_RULES.items():
        for pattern, weight, _ in patterns:
            if pattern.search(text):
                scores[category] += weight

    best_category = "Other"
    best_score = 0
    for category in CATEGORY_PRECEDENCE:
        if category == "Other":
            continue
        score = scores[category]
        if score > best_score:
            best_score = score
            best_category = category

    return best_category


def assign_priority(description: str) -> str:
    """Assign Low, Medium, or High priority deterministically from keywords."""
    text = (description or "").strip()
    if not text:
        return "Low"

    for pattern, _ in _COMPILED_HIGH_RULES:
        if pattern.search(text):
            return "High"

    for pattern, _ in _COMPILED_MEDIUM_RULES:
        if pattern.search(text):
            return "Medium"

    return "Low"


def resolve_channel(category: str) -> str:
    """Map a ticket category to its destination 7A channel ID."""
    return CHANNEL_MAP.get(category, "it-help")


def triage_ticket(description: str) -> Dict[str, str]:
    """Run full deterministic triage returning category, priority, and channel_id."""
    category = classify_category(description)
    priority = assign_priority(description)
    channel_id = resolve_channel(category)
    return {
        "category": category,
        "priority": priority,
        "channel_id": channel_id,
    }


def priority_rank(priority: str) -> int:
    """Return numeric sort rank so High < Medium < Low."""
    return {"High": 0, "Medium": 1, "Low": 2}.get(priority, 3)
