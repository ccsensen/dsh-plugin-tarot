"""Position-based reading prompts for project RWS spreads, independent of card adjacency."""

from .assets import load_json
from .errors import DomainError

# Each edge is a question to assess, not an assertion of causality or elemental dignity.
_TEXT = load_json("interpretation/combinations.json")
_LAYOUT = {
    "situation_obstacle_advice": (
        (1, 2, "制约"),
        (2, 3, "缓解"),
        (1, 3, "支持"),
    ),
    "past_present_future": (
        (1, 2, "延续"),
        (2, 3, "转折"),
        (1, 3, "对照"),
    ),
    "relationship_7": (
        (1, 2, "对照"),
        (3, 4, "支持"),
        (4, 5, "冲突"),
        (5, 6, "缓解"),
        (6, 7, "转折"),
    ),
    "decision_ab_5": (
        (1, 2, "支持"),
        (1, 3, "支持"),
        (2, 3, "对照"),
        (2, 4, "制约"),
        (3, 4, "制约"),
        (4, 5, "缓解"),
    ),
    "celtic_10": (
        (1, 2, "制约"),
        (3, 4, "延续"),
        (5, 6, "对照"),
        (7, 8, "冲突"),
        (9, 10, "对照"),
        (6, 10, "转折"),
    ),
    "sephiroth_10": (
        (1, 6, "支持"),
        (2, 3, "制约"),
        (4, 5, "冲突"),
        (7, 8, "对照"),
        (6, 9, "转折"),
        (9, 10, "支持"),
    ),
}
PAIRS = {
    key: tuple((a, b, relation, _TEXT["focus"][key][f"{a}-{b}"]) for a, b, relation in edges)
    for key, edges in _LAYOUT.items()
}


def _interaction(kind, a, b):
    # Role-based hypotheses, grounded in the actual orientation-specific keywords.
    x, y = (("、".join(card["keywords"]) or card["label"]) for card in (a, b))
    return _TEXT["interaction"][kind].format(x=x, y=y)


def analyze_combinations(facts, knowledge):
    template = facts["reading"]["template_id"]
    if facts["reading"].get("deck_profile", "rws-gd-v1") != "rws-gd-v1" or template not in PAIRS:
        return None
    cards = {c["position"]: c for c in facts["cards"]}
    notes = {n["card_id"]: n for n in knowledge["cards"]}
    positions = facts["spread"]["positions"]
    required = {i for a, b, *_ in PAIRS[template] for i in (a, b)}
    if (set(cards) != required or len(cards) != len(facts["cards"]) or len(notes) != len(cards)
            or len(positions) != len(cards) or facts["spread"]["template_id"] != template):
        raise DomainError("INVALID_SPREAD", "组合分析所需的牌位不完整", 422)
    evidence = {}
    for i, pos in enumerate(positions, 1):
        card = cards[i]
        note = notes.get(card["card_id"])
        orientation = card["orientation"]
        if (not note or note["orientation"] != orientation or orientation not in ("upright", "reversed")
                or pos["index"] != i or card["position_name"] != pos["name"]):
            raise DomainError("INVALID_SPREAD", "组合分析牌面与牌位或方向不符", 422)
        keywords = note["modern_keywords"][:2]
        direction = "正位" if orientation == "upright" else "逆位"
        evidence[i] = {
            "position": i, "card_id": card["card_id"], "orientation": orientation,
            "role": pos["name"], "keywords": keywords,
            "label": f"{pos['name']}的{card['name']}{direction}" + ("（" + "、".join(keywords) + "）" if keywords else ""),
        }

    links = []
    for left, right, kind, focus in PAIRS[template]:
        a, b = evidence[left], evidence[right]
        shared = sorted(set(a["keywords"]) & set(b["keywords"]))
        links.append({
            "positions": [left, right], "card_ids": [a["card_id"], b["card_id"]],
            "relation": kind, "focus": focus, "shared_keywords": shared,
            "reversed_positions": [v["position"] for v in (a, b) if v["orientation"] == "reversed"],
            "interaction": _interaction(kind, a, b),
        })
    return {
        "version": "rws-position-pairs-v1", "template_id": template,
        "evidence": list(evidence.values()), "links": links,
        "guidance": _TEXT["guidance"],
    }
