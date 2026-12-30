"""Project interpretation hints for frozen RWS draws. Never change the drawn direction."""

from .assets import load_json, reading_copy
import re

_COPY = reading_copy("direction")

_NOTES = load_json("interpretation/orientation.json")
TYPES = {"blocked": "能量受阻", "excessive": "能量过度", "insufficient": "能量不足",
         "internalized": "能量内在化", "delayed": "发展延迟"}

# Only match the card-specific pair, not the generic suffix (all 78 include 延迟).
_SIGNALS = _NOTES["signals"]
_SCENES = {key: tuple(row) for key, row in _NOTES["scenes"].items()}
# Position numbers follow the frozen project layouts, not the list order.
_ROLES = {
    "situation_obstacle_advice": ("present", "obstacle", "advice"),
    "past_present_future": ("past", "present", "future"),
    "relationship_7": ("self", "other", "present", "resource", "obstacle", "advice", "future"),
    "decision_ab_5": ("present", "option_a", "option_b", "factor", "advice"),
    "celtic_10": ("present", "obstacle", "root", "past", "goal", "future", "self", "external", "inner", "future"),
    "sephiroth_10": ("goal", "drive", "structure", "resource", "boundary", "balance", "inner", "expression", "root", "action"),
}
_FOCUS = _NOTES["focus"]
_CHECKS = _NOTES["checks"]
_HERMIT = {key: tuple(row) for key, row in _NOTES["hermit"].items()}


def _signals(keywords):
    return [kind for kind, pattern in _SIGNALS.items() if any(re.search(pattern, k) for k in keywords)]


def analyze_orientation(facts, combinations, elements):
    reading = facts["reading"]
    template = reading["template_id"]
    if not combinations or reading.get("deck_profile", "rws-gd-v1") != "rws-gd-v1" or template not in _ROLES:
        return None
    scene = reading["scene"]
    scene_note, scene_type = _SCENES[scene]
    evidence = {item["position"]: item for item in combinations["evidence"]}
    centers = {row["center"]["position"]: row for row in elements["centers"]}
    rows = []
    for i, item in sorted(evidence.items()):
        role = _ROLES[template][i - 1]
        keywords = item["keywords"]
        base = "、".join(keywords) or _COPY["default"]
        peers = []
        for link in combinations["links"]:
            if i in link["positions"]:
                a, b = link["positions"]
                peers.append(b if i == a else a)
        center = centers.get(i)
        kind, candidates = None, []
        basis = _COPY["upright"]
        direction = f"{item['role']}：{_FOCUS.get(role, '结合该位置核对')}（{base}）"
        if item["orientation"] == "reversed":
            candidates = _signals(keywords)
            if item["card_id"] == "hermit" and role in _HERMIT:
                kind, direction = _HERMIT[role]
                candidates = [kind]
                basis = _COPY["hermit"]
            elif candidates:
                # Context can disambiguate only types supported by this card's own meanings.
                related = {k for p in peers for k in _signals(evidence[p]["keywords"])}
                shared = [k for k in candidates if k in related]
                preferred = {"future": "delayed", "obstacle": "blocked", "inner": "internalized",
                             "resource": "insufficient", "boundary": "excessive"}.get(role)
                if preferred in candidates:
                    kind, basis = preferred, _COPY["role"]
                elif len(shared) == 1:
                    kind, basis = shared[0], _COPY["shared"]
                elif scene_type in candidates:
                    kind, basis = scene_type, _COPY["scene"]
                elif len(candidates) == 1:
                    kind, basis = candidates[0], _COPY["signal"]
                else:
                    basis = _COPY["mixed"]
            else:
                basis = _COPY["unclassified"]
        checks = [scene_note]
        if kind:
            checks.append(_CHECKS[kind])
        if peers:
            checks.append("对照" + "、".join(f"{p}号{evidence[p]['role']}" for p in peers) + "核实")
        if center:
            checks.append(center["summary"])
        rows.append({
            "position": i, "position_name": item["role"], "card_id": item["card_id"],
            "orientation": item["orientation"], "keywords": keywords, "role": role,
            "reversal_type": kind, "candidates": candidates, "basis": basis,
            "related_positions": peers, "element_effect": center["assessment"] if center else None,
            "direction": "。".join([direction, *checks]),
        })
    return {"version": "rws-orientation-position-v1", "template_id": template, "scene": scene,
            "types": TYPES, "cards": rows}
