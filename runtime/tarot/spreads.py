"""Use the same versioned layout and scene data as the reading engine."""
from .assets import load_json


def _tables():
    data = load_json("knowledge/knowledge.json")
    spreads = data["spreads"]
    for key, spread in spreads.items():
        expected = list(range(1, spread["card_count"] + 1))
        if key != spread["template_id"] or [p["index"] for p in spread["positions"]] != expected:
            raise ValueError("Invalid spread layout")
    return [tuple(row) for row in data["sephiroth"]], spreads, data["scenes"]


SEPHIROTH, SPREADS, SCENES = _tables()
