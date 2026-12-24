"""
First-pass triage of a counselling request: which topics it touches and how
urgent it looks. Keyword rules for now (same rules as the portal's mock); an
AI classifier can replace `triage()` later without changing callers.
"""
import re

TOPICS = [
    "Spiritual growth",
    "Relationships & marriage",
    "Career & purpose",
    "Mental & emotional health",
    "Family",
    "Finances",
    "Academics",
    "Addiction & habits",
    "Ministry & calling",
    "Grief & loss",
    "Other",  # with the person's own words in topic_other
]

_RULES: list[tuple[str, re.Pattern]] = [
    ("Mental & emotional health", re.compile(r"anxi|depress|lonely|suicid|overwhelm|panic|fear|low")),
    ("Relationships & marriage", re.compile(r"relationship|marri|fianc|boyfriend|girlfriend|wife|husband|breakup")),
    ("Career & purpose", re.compile(r"career|job|purpose|business|work")),
    ("Addiction & habits", re.compile(r"addict|porn|smok|drink|habit|gambl")),
    ("Grief & loss", re.compile(r"died|death|grief|griev|lost my|passed")),
    ("Family", re.compile(r"parent|father|mother|sibling|family|home")),
    ("Finances", re.compile(r"debt|money|financ|loan")),
    ("Academics", re.compile(r"school|exam|project|course|universit")),
    ("Ministry & calling", re.compile(r"ministry|calling|call to|pastor|fellowship")),
]
_CRISIS = re.compile(r"suicid|kill myself|end it|harm|abuse|danger")
_SENSITIVE = {"Mental & emotional health", "Addiction & habits", "Grief & loss"}


def triage(text: str, chosen: list[str] | None = None, other: str | None = None) -> tuple[list[str], str]:
    t = f"{text or ''} {other or ''}".lower()
    found = [topic for topic, rule in _RULES if rule.search(t)]
    topics = list(dict.fromkeys([*(chosen or []), *found, *(["Other"] if (other or "").strip() else [])]))
    topics = [x for x in topics if x in TOPICS] or ["Spiritual growth"]
    if _CRISIS.search(t):
        urgency = "high"
    elif any(x in _SENSITIVE for x in topics):
        urgency = "medium"
    else:
        urgency = "low"
    return topics, urgency
