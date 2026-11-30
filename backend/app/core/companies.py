"""The group companies a person can belong to. One portal, three internally separate companies."""
import re

COMPANIES = ["Vision Infra", "Bright Vision Infra", "Global Infra"]

_KEYS = {re.sub(r"[^a-z]", "", c.lower()): c for c in COMPANIES}
_KEYS.update({"visioninfraequipmentsolutions": "Vision Infra", "visioninfraequipmentsolutionsltd": "Vision Infra",
              "viesl": "Vision Infra", "vision": "Vision Infra", "brightvision": "Bright Vision Infra",
              "global": "Global Infra", "bvi": "Bright Vision Infra", "gi": "Global Infra", "vi": "Vision Infra"})


def normalize_company(value) -> str | None:
    """'bright vision infra' / 'BRIGHT-VISION' → 'Bright Vision Infra'. None for blank; ValueError if unknown."""
    s = " ".join(str(value or "").split())
    if not s:
        return None
    key = re.sub(r"[^a-z]", "", s.lower())
    for k in (key, key.removesuffix("ltd").removesuffix("pvt").removesuffix("limited"),
              key.removesuffix("infra")):
        if k in _KEYS:
            return _KEYS[k]
    raise ValueError(f"Company must be one of: {', '.join(COMPANIES)}.")
