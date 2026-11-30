"""The group companies a person can belong to. One portal, three internally separate companies."""
import re

VISION = "Vision Infra Equipment Solutions Limited"
BRIGHT = "Bright Vision Infra"
GLOBAL = "GlobalInfra Equipment"
COMPANIES = [VISION, BRIGHT, GLOBAL]

# Short names used before (saved users are renamed by migration 0018) and common ways of typing them
OLD_NAMES = {"Vision Infra": VISION, "Global Infra": GLOBAL}

_KEYS = {re.sub(r"[^a-z]", "", c.lower()): c for c in COMPANIES}
_KEYS.update({
    "visioninfra": VISION, "visioninfraequipmentsolutions": VISION, "visioninfraequipment": VISION, "viesl": VISION,
    "vision": VISION, "vi": VISION,
    "brightvision": BRIGHT, "brightvisioninfra": BRIGHT, "bvi": BRIGHT,
    "globalinfra": GLOBAL, "globalinfraequipment": GLOBAL, "global": GLOBAL, "gi": GLOBAL, "gie": GLOBAL,
})


def normalize_company(value) -> str | None:
    """'vision infra equipment solutions ltd' → the full name. None for blank; ValueError if unknown."""
    s = " ".join(str(value or "").split())
    if not s:
        return None
    key = re.sub(r"[^a-z]", "", s.lower())
    for k in (key, key.removesuffix("limited").removesuffix("ltd").removesuffix("pvt").removesuffix("private"),
              key.removesuffix("ltd").removesuffix("pvt").removesuffix("private").removesuffix("limited")):
        if k in _KEYS:
            return _KEYS[k]
    raise ValueError(f"Company must be one of: {', '.join(COMPANIES)}.")
