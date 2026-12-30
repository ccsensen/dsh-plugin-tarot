"""Deterministic observations; no personality inference or prediction scores."""

from collections import Counter
from itertools import combinations

from .element_analysis import analyze_elements
from .assets import reading_copy

_COPY = reading_copy("features")

VERSION = "gd-rws-features-1"


def analyze_v1(facts, knowledge):
    cards = facts["cards"]
    suits, orientations, ranks, numbers = Counter(), Counter(), Counter(), Counter()
    paths, courts, numbered = [], [], []
    for card in cards:
        c = card["correspondence"]
        orientations[card["orientation"]] += 1
        if c.get("suit"):
            suits[c["suit"]] += 1
        if c["kind"] == "path":
            paths.append({"card_id": card["card_id"], **c})
        elif c["kind"] == "court":
            rank = card["card_id"].split("_of_")[0]
            ranks[rank] += 1
            courts.append({"card_id": card["card_id"], "rank": rank, **c})
        elif c["kind"] == "number":
            numbers[str(c["sephirah"])] += 1
            numbered.append({"card_id": card["card_id"], **c})
    shared = []
    for a, b in combinations(paths, 2):
        endpoints = sorted(set(a["endpoints"]) & set(b["endpoints"]))
        if endpoints:
            shared.append({"card_ids": [a["card_id"], b["card_id"]], "shared_endpoints": endpoints})
    elements = analyze_elements(facts, knowledge)
    adjacent = []
    for group in elements["centers"]:
        left, center, right = group["left"], group["center"], group["right"]
        for a, b, side in ((left, center, left), (center, right, right)):
            if side["relation"] != "not_classified":
                adjacent.append({"card_ids": [a["card_id"], b["card_id"]], "relation": side["relation"]})
    return {
        "version": VERSION,
        "card_count": len(cards),
        "major_count": len(paths),
        "minor_count": len(cards) - len(paths),
        "suit_counts": {s: suits[s] for s in ("wands", "cups", "swords", "pentacles")},
        "orientation_counts": {o: orientations[o] for o in ("upright", "reversed")},
        "repeated_court_ranks": {k: v for k, v in sorted(ranks.items()) if v > 1},
        "repeated_numbers": {k: v for k, v in sorted(numbers.items()) if v > 1},
        "paths": paths,
        "number_correspondences": numbered,
        "court_correspondences": courts,
        "shared_path_endpoints": shared,
        "adjacent_suit_relations": adjacent,
        "element_relation_scope": elements["scope"],
        "element_centers": elements["centers"],
        "conventions": {
            "suit_counts": _COPY["suit_counts"],
            "repeated_numbers": _COPY["numbers"],
            "court_correspondences": _COPY["court"],
            "adjacent_suit_relations": elements["scope"]["reason"],
            "source_ref": elements["scope"]["source_ref"],
        },
    }


def analyze(facts, knowledge, version=VERSION):
    if version == VERSION:
        return analyze_v1(facts, knowledge)
    if version != "gd-rws-features-2":
        from .errors import DomainError

        raise DomainError("REPORT_POLICY_UNSUPPORTED", "特征版本不可用", 409)
    result = analyze_v1(facts, knowledge)
    result["version"] = version
    return result
