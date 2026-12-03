"""Photo triage policy: accept almost everything real, reject only clear noise.

The old gate asked the model one binary question ("is this a valid grievance?")
and threw the citizen out on any "no" - including for soft reasons like blur,
low light or a photo with people in it. That lost genuine complaints.

Now the model classifies *what kind of non-grievance* an image is, and the
decision is made here, in code:

* reject only for explicit non-grievance classes (selfie, document, screenshot,
  meme, private indoor, unreadable) - the categories the model is reliable on;
* accept with ``needs_review`` when the model is merely unsure or negative
  without naming a class, so a human decides instead of the citizen losing the
  report;
* degrade to a generic "Other" report (never a dead end) when the model is
  unreachable, unless ``TRIAGE_FALLBACK_ON_ERROR=false``.

``TRIAGE_STRICT_MODE=true`` restores the old, unforgiving behaviour.
"""
from config import get_env

#: Non-grievance classes the model is allowed to reject on.
HARD_REJECT_TYPES = ("selfie", "document", "screenshot", "meme",
                     "indoor_private", "unreadable")

#: AI labels understood by core.seed (the dashboard's category table).
ACCEPT_CATEGORIES = (
    "Sanitation", "Drainage", "Lighting", "Cleanliness", "Fire",
    "Road Infra", "Road Damage", "Road Infrastructure", "Bridge Damage",
    "Water Supply", "Water Shortage", "Pipeline Leakage", "Contaminated Water",
    "Power Outage", "Transformer Damage", "Electrical Damage", "Street Electricity",
    "Land Revenue", "Mutation", "Certificates", "Revenue Other",
    "Other",
)

_SEVERITIES = ("High", "Medium", "Low")

FALLBACK_DESCRIPTION = "Issue reported from a photo; details need an officer to read them."

REJECT_HINTS = {
    "selfie": "That looks like a photo of a person rather than the problem.",
    "document": "That looks like a document or a photo of paper.",
    "screenshot": "That looks like a screenshot or a photo of a screen.",
    "meme": "That looks like a meme, sticker or illustration.",
    "indoor_private": "That looks like a private indoor scene, not a public place.",
    "unreadable": "The problem is not visible in this photo.",
}

RETRY_HINT = ("Send a photo of the problem itself - the road, drain, garbage pile, "
              "street light or water issue - and I will register it.")

PROMPT = """You triage photos sent to a district public-grievance system in India.
Most photos are genuine reports. Accept anything that plausibly shows a problem
in a public or shared space, even when the photo is imperfect.

ACCEPT (is_valid = true) when the photo plausibly shows:
- garbage, dumping, overflowing bins, choked drains, open manholes, sewage
- roads: potholes, cracks, broken footpaths, water logging, debris, broken bridges
- street lights, poles, dangling wires, transformers, meters, power infrastructure
- water: leakage, burst pipes, low pressure, dirty water, broken hand pumps, tanks
- public buildings, parks, bus stops, signage or walls in bad condition
- damage from rain, fire, accident or construction in a public area
Tolerate: night shots, rain, glare, motion blur, low resolution, close-ups, wide
shots, people or vehicles in the frame, and several problems at once. If there is
more than one problem, describe the most serious one.
Never reject for poor quality alone, for a person appearing in the photo, or
because the problem looks small.

REJECT (is_valid = false) only when the image clearly is one of these, and say
which in "non_grievance_type":
- a selfie/portrait where the person is the subject           -> "selfie"
- a document, certificate, form, ID, or a photo of paper      -> "document"
- a screenshot, or a photo of a screen showing an app or chat -> "screenshot"
- a meme, sticker, cartoon, logo or wallpaper                 -> "meme"
- a private indoor room with no civic problem                 -> "indoor_private"
- unreadable: black frame, covered lens, pure blur            -> "unreadable"

When you are unsure between accepting and rejecting: ACCEPT, set confidence low
(0.2-0.4) and use category "Other".

Category must be one of: Sanitation, Drainage, Lighting, Cleanliness, Fire,
Road Infra, Road Damage, Road Infrastructure, Bridge Damage, Water Supply,
Water Shortage, Pipeline Leakage, Contaminated Water, Power Outage,
Transformer Damage, Electrical Damage, Street Electricity, Land Revenue,
Mutation, Certificates, Revenue Other, Other.
Mapping: garbage/trash -> Sanitation, choked drain -> Drainage, street light ->
Lighting, pothole or broken road -> Road Infra, broken bridge -> Bridge Damage,
pipe leak -> Pipeline Leakage, no water -> Water Shortage, dirty water ->
Contaminated Water, power cut -> Power Outage, transformer -> Transformer Damage,
anything else or unclear -> Other.

Severity: High when there is a safety risk or many people are affected,
Medium for a normal civic defect, Low for cosmetic or minor issues.

Return JSON ONLY:
{
  "is_valid": true,
  "non_grievance_type": "none",
  "rejection_reason": "",
  "category": "Sanitation",
  "severity": "Medium",
  "description": "one sentence describing the visible problem and place",
  "confidence": 0.0
}
"""


def _flag(name: str, default: str = "false") -> bool:
    return get_env(name, default).strip().lower() not in ("0", "false", "no", "off")


def strict_mode(strict=None) -> bool:
    return _flag("TRIAGE_STRICT_MODE") if strict is None else bool(strict)


def _text(value, limit: int = 300) -> str:
    return " ".join(str(value or "").split())[:limit]


def _category(value) -> str:
    wanted = _text(value, 80).lower()
    for name in ACCEPT_CATEGORIES:
        if name.lower() == wanted:
            return name
    return "Other"


def _severity(value) -> str:
    wanted = _text(value, 20).title()
    return wanted if wanted in _SEVERITIES else "Medium"


def _confidence(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.5
    return min(1.0, max(0.0, number))


def _non_grievance_type(raw: dict) -> str:
    kind = _text(raw.get("non_grievance_type"), 30).lower().replace(" ", "_")
    return kind if kind in HARD_REJECT_TYPES else "none"


def _fallback() -> dict:
    """Model unreachable: keep the report, flag it for a human."""
    if not _flag("TRIAGE_FALLBACK_ON_ERROR", "true"):
        return {
            "accepted": False, "reason": "The automatic photo check is unavailable.",
            "category": "Other", "severity": "Medium",
            "description": FALLBACK_DESCRIPTION, "confidence": 0.0,
            "needs_review": False, "non_grievance_type": "none",
        }
    return {
        "accepted": True, "reason": "", "category": "Other", "severity": "Medium",
        "description": FALLBACK_DESCRIPTION, "confidence": 0.0,
        "needs_review": True, "non_grievance_type": "none",
    }


def classify(raw, *, strict=None) -> dict:
    """Turn the model's JSON into a decision the bot can act on.

    Returns ``{accepted, reason, category, severity, description, confidence,
    needs_review, non_grievance_type}``.
    """
    strict = strict_mode(strict)
    if not isinstance(raw, dict) or not raw:
        return _fallback()

    kind = _non_grievance_type(raw)
    valid = raw.get("is_valid")
    category = _category(raw.get("category"))
    description = _text(raw.get("description"))
    confidence = _confidence(raw.get("confidence"))
    severity = _severity(raw.get("severity"))
    needs_review = False

    if strict:
        # Legacy behaviour: trust the binary flag only.
        accepted = valid is True
        reason = "" if accepted else (_text(raw.get("rejection_reason"))
                                      or REJECT_HINTS["unreadable"])
    elif kind != "none":
        accepted = False
        reason = _text(raw.get("rejection_reason")) or REJECT_HINTS[kind]
    elif valid is True:
        accepted = True
        reason = ""
    elif valid is False:
        # A soft "no" (blurry, unclear, "unrelated object") must not bin a
        # citizen's report - register it and let an officer decide.
        accepted = True
        needs_review = True
        reason = ""
    else:                                    # flag missing: judge by content
        accepted = bool(description) or category != "Other"
        needs_review = not accepted or confidence < 0.4
        reason = "" if accepted else REJECT_HINTS["unreadable"]

    if accepted and not description:
        description = FALLBACK_DESCRIPTION
        needs_review = True
    if accepted and category == "Other" and confidence < 0.4:
        needs_review = True

    return {
        "accepted": accepted,
        "reason": reason,
        "category": category,
        "severity": severity,
        "description": description,
        "confidence": confidence,
        "needs_review": needs_review,
        "non_grievance_type": kind,
    }


def rejection_message(decision: dict) -> str:
    """Citizen-facing text for a rejected photo (always invites a retry)."""
    reason = decision.get("reason") or REJECT_HINTS["unreadable"]
    return (f"<b>That photo was not used</b>\n\n{reason}\n\n{RETRY_HINT}")
