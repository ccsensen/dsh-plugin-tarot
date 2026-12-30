"""Qualitative RWS side influences. No numeric scores or orientation changes."""

import re
from .assets import reading_copy

_COPY = reading_copy("elements")

# Project layouts for the frozen v1 spreads, not implicit array adjacency.
_ROWS = {
    "situation_obstacle_advice": ("现状", "阻碍", "建议"),
    "past_present_future": ("过去影响", "现在状态", "未来趋势"),
}
_ELEMENTS = {"wands": "fire", "cups": "water", "swords": "air", "pentacles": "earth"}
_LABELS = _COPY["assessment"]


def _relation(center, neighbor, rules):
    if not center or not neighbor:
        return "not_classified"
    if center == neighbor:
        return "same_suit"
    for key in ("opposed", "friendly"):
        if any(set(pair) == {center, neighbor} for pair in rules.get(key, ())):
            return key
    return "unspecified"


def _suit(card):
    corr = card["correspondence"]
    suit = corr.get("suit")
    if (corr.get("kind") in ("number", "court") and suit in _ELEMENTS
            and corr.get("suit_element") == _ELEMENTS[suit]):
        return suit
    return None


def element_result(scope, centers):
    """V1 and V2 share the same verified layout, even for an unclassified center."""
    edges = []
    position = None
    if scope["enabled"] and centers:
        row, = centers
        position = row["center"]["position"]
        edges = [[row["left"]["position"], position], [position, row["right"]["position"]]]
    return {"scope": scope, "centers": centers, "center_position": position, "adjacent_positions": edges}


def analyze_elements(facts, knowledge):
    reading, spread = facts["reading"], facts["spread"]
    if reading.get("deck_profile", "rws-gd-v1") != "rws-gd-v1":
        return None
    template = reading["template_id"]
    rules = knowledge["element_rules"]
    scope = {
        "template_id": template, "version": "rws-flanks-v1", "enabled": False,
        "full_dignity_scoring_enabled": False, "source_ref": rules["source_ref"],
        "locator": rules["locator"], "status": "no_verified_layout",
        "reason": _COPY["no_neighbors"],
    }
    roles = _ROWS.get(template)
    cards = {card["position"]: card for card in facts["cards"]}
    if (not roles or spread.get("template_id") != template or spread.get("version") != "1.0"
            or len(facts["cards"]) != 3 or set(cards) != {1, 2, 3}
            or tuple(cards[i]["position_name"] for i in (1, 2, 3)) != roles):
        return element_result(scope, [])

    def evidence(i):
        card = cards[i]
        suit = _suit(card)
        return {"position": i, "role": roles[i-1], "card_id": card["card_id"],
                "suit": suit, "element": _ELEMENTS.get(suit)}

    left, center, right = map(evidence, (1, 2, 3))
    for side in (left, right):
        side["relation"] = _relation(center["suit"], side["suit"], rules)
    relations = [left["relation"], right["relation"]]
    support = sum(r in ("same_suit", "friendly") for r in relations)
    pressure = relations.count("opposed")
    if not center["suit"]:
        state = "unknown_center"
    elif support == 2:
        state = {2: "same_element", 1: "supported", 0: "friendly"}[relations.count("same_suit")]
    elif pressure == 2:
        state = "constrained"
    elif support and pressure:
        state = "mixed"
    else:
        state = "partial" if support or pressure else "unknown"
    scope.update(enabled=True, status="project_three_card_layout",
                 reason=_COPY["flanks"])
    row = {"left": left, "center": center, "right": right,
           "support_count": support, "constraint_count": pressure,
           "assessment": state, "summary": _LABELS[state]}
    return element_result(scope, [row])


class ElementAdjacencyError(ValueError):
    """Use fixed repair messages only, never the rejected report."""

    def __init__(self, message, *, reason, positions, edges, path):
        self.details = {"path": list(path), "reason": reason, "positions": sorted(positions), "adjacent_positions": edges}
        super().__init__(message)


_NUMBER = r"(?:10|[1-9一二三四五六七八九十])"
_POSITION = re.compile(
    rf"(?<!\d)(?:第|牌位)?({_NUMBER})(?:号|位|张|(?=[、与和及/](?:第)?{_NUMBER}[号位张]))")
_PAIR = re.compile(
    rf"(?<![\d杖杯剑币])(?:位置|牌位|第)?({_NUMBER})[、和与及/—–-](?:位置|牌位|第)?({_NUMBER})(?!\d|度|质点)")
_DIGITS = {word: n for n, word in enumerate("一二三四五六七八九十", 1)}
_NEIGHBOR = re.compile(r"相邻|邻接|紧邻|毗邻|为邻|邻牌|邻位|挨着|旁边(?:就)?是")
_DENIAL = re.compile(
    r"并非|不能|不可|不应|不宜|不算|不属|不构成|不视为|不代表|不表示|无法|未定义|未启用|"
    r"(?:[未不](?:设定|规定|给出|提供|涉及|讨论|使用|采用|计算|推导|分析|假定|考虑|应用|推定|做)|无)"
    r"(?:明确的?)?(?:空间|左右|元素|牌位)?(?:邻位|相邻|邻接|邻牌)|"
    r"(?:邻位|相邻|邻接|邻牌)(?:关系|依据|条件|判断|规则)?(?:不适用|未核实|未校定|不成立|不明确|未给出|未提供)|"
    r"未分类|未确定|未按|未把|不判断|不推断|不按|不作|不凭|不相邻|不是|没有|无从|不足以|并不|"
    r"是否|假如|如果|若|不判|不以|无依据|不(?:直接|互为|彼此|算作)?(?:相邻|邻牌|邻位|邻接|毗邻|紧邻|为邻|挨着)")
_OTHER_CONTEXT = re.compile(
    r"生命之?树|原典|(?:用户|你的?)原话|你(?:提到|问|说)|邻牌条件下|"
    r"相邻(?:条件参考|关系条件|关系规则|关系定性)|相邻时")
_EFFECT = re.compile(r"增强|加强|强化|削弱|减弱|受克|压制|(?:共同|直接|形成|两侧的?)(?:支持|制约)|"
                     r"(?:支持|制约)了?中心|属(?:于)?友好|关系为友好")
_CENTER = r"(?:中心|中间|现在位|第二位|第2位|现状位|阻碍位)牌?"
_BOTH_FLANKS = re.compile(
    rf"{_CENTER}的(?:左右|两侧|两张|两个)?邻牌|(?:分别|都|均|各自)(?:与{_CENTER}相邻|紧邻{_CENTER})|左右邻牌|两侧邻牌")
_MUTUAL = re.compile(r"互为|彼此|相互|两两|互相")


def _prose(value, ids=(), path=()):
    """Inspect generated prose, excluding copied facts and reference arrays."""
    if isinstance(value, str):
        yield value, ids, path
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _prose(item, ids, (*path, index))
    elif isinstance(value, dict):
        for key, item in value.items():
            if key not in ("card_ids", "source_refs", "card_id", "correspondence", "orientation"):
                yield from _prose(item, value.get("card_ids", ids), (*path, key))


def _position(token):
    return _DIGITS[token] if token in _DIGITS else int(token)


def _positions(text, cards):
    # A claim can cite all three cards or discuss only a subset. Local names
    # and explicit positions identify the pair more precisely than card_ids.
    positions = {c["position"] for c in cards if c["name"] in text or c["position_name"] in text}
    positions.update(_position(token) for token in _POSITION.findall(text))
    if re.search(r"首尾|两端|三张牌?两两|左(?:侧)?牌[与和、]右(?:侧)?牌|"
                 r"左右两张牌?(?:互为邻牌|(?:互相|彼此)?相邻)", text):
        positions.update((1, len(cards)))
    return positions


def _invalid_neighbor(part, previous, cards, cited, edges):
    """Return the offending positions, or None when no false edge is asserted."""
    if not edges:
        return _positions(part, cards) or cited
    # Both wings can border the center without bordering one another.
    if _BOTH_FLANKS.search(part) and not _MUTUAL.search(part):
        return None
    # Evaluate explicit edges independently.
    pairs = _PAIR.findall(part)
    if pairs:
        return next((pair for pair in (frozenset(map(_position, p)) for p in pairs)
                     if pair not in edges), None)
    positions = _positions(part, cards) or _positions(previous, cards)
    if len(positions) < 2 and len(cited) == 2 and positions <= cited:
        positions = cited
    return positions if len(positions) == 2 and positions not in edges else None


def validate_element_adjacency(report, facts, elements):
    """Check layout assertions independently of semantic spread combinations."""
    if elements is None:  # The Thoth profile has separate rules.
        return
    cards = facts["cards"]
    by_id = {c["card_id"]: c["position"] for c in cards}
    edges = {frozenset(pair) for pair in elements["adjacent_positions"]}
    unknown = not edges or elements["centers"][0]["assessment"] == "unknown_center"
    for text, ids, path in _prose(report):
        cited = {by_id[cid] for cid in ids}
        for sentence in re.findall(r"[^。；;！!？?\n]+[？?]?", text):
            if not (_NEIGHBOR.search(sentence) or (unknown and _EFFECT.search(sentence))):
                continue
            if re.search(r"[？?]", sentence):
                continue
            parts = re.split(r"[，,]|但是?|然而|不过|可是|所以|因此", re.sub(r"\s+", "", sentence))
            for index, part in enumerate(parts):
                if _DENIAL.search(part) or _OTHER_CONTEXT.search(part):
                    continue
                adjacent = _NEIGHBOR.search(part)
                if not adjacent and not (unknown and _EFFECT.search(part)):
                    continue
                previous = parts[index - 1] if index else ""
                invalid = _invalid_neighbor(part, previous, cards, cited, edges) if adjacent else None
                if invalid is not None:
                    hint = (_COPY["edges"].format(elements['adjacent_positions'])
                            if edges else _COPY["no_edges"])
                    raise ElementAdjacencyError(
                        f"沿用原牌阵，复核第 {sorted(invalid)} 位的邻接表述。{hint}",
                        reason="invalid_edge", positions=invalid, edges=elements["adjacent_positions"], path=path)
                if unknown and _EFFECT.search(part) and (
                        re.search(r"元素|花色|两侧|左右邻牌", part) or _NEIGHBOR.search(previous)):
                    raise ElementAdjacencyError(
                        _COPY["unknown_center"],
                        reason="unverified_effect", positions=_positions(part, cards) or cited,
                        edges=elements["adjacent_positions"], path=path)
