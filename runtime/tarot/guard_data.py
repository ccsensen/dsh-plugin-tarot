"""Shared, versioned report validation vocabulary."""
import re

from .assets import load_json
from .spreads import SEPHIROTH

_GUARD = load_json("rules/guard.json")
POSITION_ALIASES = {
    name: {int(index): aliases for index, aliases in rows.items()}
    for name, rows in _GUARD["position_aliases"].items()
}
POSITION_ALIASES["sephiroth_10"] = {idx: [key, label, meaning]
                                    for idx, key, label, meaning, _ in SEPHIROTH}
IMAGE_TERMS = "|".join(re.escape(term) for term in _GUARD["image_terms"])
