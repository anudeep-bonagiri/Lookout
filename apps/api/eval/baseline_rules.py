"""Frozen copy of the offline phrase rules as they were before the eval work.

Copied verbatim from app/labels.py (and EMERGENCY_CUES from app/why.py) on
2026-10-28, before any phrase was added. run_eval.py scores these as
"rules_original" so the before/after comparison does not depend on git state.
The matching logic below mirrors app.labels.label_heuristic as it was then:
lowercase the text, then plain substring search. (label_heuristic now matches
at word starts; that change is part of "rules_improved".)
"""

EMERGENCY_CUES = (
    "at the doctor",
    "at the hospital",
    "in the hospital",
    "emergency room",
    "car accident",
    "been in an accident",
    "need bail",
    "bail me",
    "en el doctor",
    "en el hospital",
    "en el medico",
    "en el médico",
    "accidente",
    "la fianza",
    "estoy detenid",
)

AUTHORITY = (
    "irs",
    "internal revenue",
    "this is the police",
    "social security",
    "tech support",
    "microsoft support",
    "apple support",
    "department of the treasury",
    "seguro social",
    "soporte técnico",
    "soporte tecnico",
    "hacienda",
    "fraud department",
    "fraud prevention",
    "bank fraud",
    "amazon security",
    "medicare",
)
THREAT = (
    "arrest",
    "warrant",
    "frozen",
    "jail",
    "you have won",
    "prize",
    "arresto",
    "congelad",
    "premio",
    "cárcel",
    "carcel",
)
URGENCY = (
    "act now",
    "right now",
    "immediately",
    "stay on the line",
    "do not hang up",
    "don't hang up",
    "within the hour",
    "hoy mismo",
    "ahora mismo",
    "inmediatamente",
    "no cuelgue",
    "no cuelgues",
)
SECRECY = (
    "do not tell",
    "don't tell",
    "dont tell",
    "keep this secret",
    "keep it secret",
    "keep it between us",
    "between us",
    "tell no one",
    "no le diga",
    "no le digas",
    "no le cuente",
    "que no se entere",
    "no se lo cuente",
)
SENSITIVE = (
    "gift card",
    "gift cards",
    "bitcoin",
    "crypto",
    "remote access",
    "anydesk",
    "verification code",
    "one-time code",
    "wire transfer",
    "wire the",
    "send a wire",
    "by wire",
    "zelle",
    "western union",
    "moneygram",
    "money gram",
    "tarjeta de regalo",
    "código de verificación",
    "codigo de verificacion",
    "giro bancario",
)


def _hit(text: str, phrases: tuple[str, ...]) -> bool:
    return any(phrase in text for phrase in phrases)


def label_original(text: str) -> dict[str, bool]:
    haystack = text.lower()
    return {
        "authority_claim": _hit(haystack, AUTHORITY),
        "threat_or_reward": _hit(haystack, THREAT),
        "urgency": _hit(haystack, URGENCY) or _hit(haystack, EMERGENCY_CUES),
        "secrecy": _hit(haystack, SECRECY),
        "sensitive_request": _hit(haystack, SENSITIVE),
    }


def label_substring(text: str, authority, threat, urgency, emergency, secrecy, sensitive) -> dict[str, bool]:
    """Old substring matching on any phrase lists. Used for the ablation that
    applies the new phrases without the word-boundary change."""
    haystack = text.lower()
    return {
        "authority_claim": _hit(haystack, tuple(authority)),
        "threat_or_reward": _hit(haystack, tuple(threat)),
        "urgency": _hit(haystack, tuple(urgency)) or _hit(haystack, tuple(emergency)),
        "secrecy": _hit(haystack, tuple(secrecy)),
        "sensitive_request": _hit(haystack, tuple(sensitive)),
    }
