from __future__ import annotations

import hashlib
import json
import unicodedata
from datetime import datetime, timezone
from typing import Any

from .errors import QueryError
from .spreads import SCENES, SPREADS

CACHE_SECONDS = 3600
SPREAD_POSITIONS = {
    key: tuple(position["name"] for position in value["positions"])
    for key, value in SPREADS.items()
}
TEMPLATES = tuple(SPREAD_POSITIONS)
RWS_CARD_IDS = frozenset(
    "fool magician high_priestess empress emperor hierophant lovers chariot strength hermit "
    "wheel_of_fortune justice hanged_man death temperance devil tower star moon sun judgement world".split()
) | frozenset(
    f"{rank}_of_{suit}"
    for suit in ("wands", "cups", "swords", "pentacles")
    for rank in "ace two three four five six seven eight nine ten page knight queen king".split()
)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def parse_reading(body: dict[str, Any]) -> tuple[dict[str, Any], str]:
    question = str(body.get("question") or "").strip()
    context = str(body.get("context") or "").strip()
    if not 2 <= len(question) <= 4000:
        raise QueryError("塔罗问题需要2至4000字符", code="INVALID_INPUT", status=422)
    if len(context) > 8000:
        raise QueryError("塔罗背景最多8000字符", code="INVALID_INPUT", status=422)
    if body.get("deck_profile") not in (None, "", "rws-gd-v1"):
        raise QueryError("本次仅开放韦特／黄金黎明体系", code="INVALID_INPUT", status=422)
    template = body.get("template_id")
    selection_source = str(body.get("selection_source") or "agent")
    if template is not None and template not in TEMPLATES:
        raise QueryError("牌阵不在本次开放范围", code="INVALID_INPUT", status=422)
    scene = body.get("scene") or "reflection"
    if scene not in SCENES:
        raise QueryError("塔罗场景无效", code="INVALID_INPUT", status=422)
    orientation = body.get("orientation_policy") or "mixed_50_50"
    if orientation not in {"mixed_50_50", "upright_only"}:
        raise QueryError("正逆位规则无效", code="INVALID_INPUT", status=422)
    if body.get("significator_card_id"):
        raise QueryError("本次不开放透特代表牌", code="INVALID_INPUT", status=422)
    reading = {
        "deck_profile": "rws-gd-v1",
        "question": question,
        "context": context,
        "template_id": template,
        "scene": scene,
        "orientation_policy": orientation,
        "option_a": str(body.get("option_a") or ""),
        "option_b": str(body.get("option_b") or ""),
    }
    if body.get("parent_cast_id"):
        reading["parent_cast_id"] = str(body["parent_cast_id"])
        reading["recast_reason"] = str(body.get("recast_reason") or "")
    return reading, selection_source


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def _matter_id(user_id: str, session_id: str | None, reading: dict[str, Any]) -> str:
    # 只合并空白和末尾问号。保留时间、否定词、人物和 A/B 顺序。
    identity = [user_id, session_id, reading["scene"],
                _normalized(reading["question"]).rstrip("?？").rstrip(),
                *(_normalized(reading[k]) for k in ("context", "option_a", "option_b"))]
    if reading.get("time_range"):
        window = reading["time_range"]
        identity.extend([window["start_date"], window["end_date"]])
    return hashlib.sha256(_json(identity).encode()).hexdigest()


def _matter_cache_key(user_id: str, session_id: str | None, reading: dict[str, Any]) -> str:
    identity = [_matter_id(user_id, session_id, reading), reading["deck_profile"],
                reading["template_id"], reading["orientation_policy"]]
    return hashlib.sha256(_json(identity).encode()).hexdigest()


def _cache_key(user_id, session_id, reading):
    identity = [user_id, session_id or "standalone", reading["deck_profile"],
                reading["template_id"], reading["orientation_policy"]]
    return hashlib.sha256(_json(identity).encode()).hexdigest()


def _validate_cast(result: Any, reading: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Reject inconsistent service output before rendering, persistence or caching."""
    def require(condition: bool, message: str) -> None:
        if not condition:
            raise QueryError(message, code="INVALID_TOOL_RESULT", status=502)

    facts = result.get("facts") if isinstance(result, dict) else None
    require(isinstance(facts, dict), "塔罗工具未返回完整牌阵")
    cast_id = facts.get("cast_id")
    require(isinstance(cast_id, str) and 0 < len(cast_id) <= 64 and cast_id == cast_id.strip()
            and result.get("cast_id", cast_id) == cast_id, "塔罗牌阵编号缺失或不一致")

    actual, spread, versions = (facts.get(k) for k in ("reading", "spread", "versions"))
    require(all(isinstance(v, dict) for v in (actual, spread, versions)), "塔罗牌阵缺少取牌或版本信息")
    # The vendor omits deck_profile for the default RWS deck in frozen readings.
    deck = reading["deck_profile"]
    require(deck == "rws-gd-v1" and versions.get("deck") == "rws-identity-1"
            and all(v.get("deck_profile", deck) == deck for v in (actual, versions)), "塔罗牌组版本不匹配")
    template = reading["template_id"]
    require(template in SPREAD_POSITIONS and actual.get("template_id") == spread.get("template_id") == template
            and versions.get("spread") == spread.get("version") == "1.0", "塔罗牌阵模板或版本不匹配")
    policy = reading["orientation_policy"]
    require(actual.get("orientation_policy") == policy, "塔罗正逆位策略不匹配")
    names = SPREAD_POSITIONS[template]
    cards, positions = facts.get("cards"), spread.get("positions")
    require(isinstance(cards, list) and isinstance(positions, list)
            and type(spread.get("card_count")) is int
            and len(cards) == len(positions) == spread["card_count"] == len(names), "塔罗牌数或牌位数量不匹配")

    seen = set()
    for i, (name, pos, card) in enumerate(zip(names, positions, cards), 1):
        require(isinstance(pos, dict) and isinstance(card, dict)
                and type(pos.get("index")) is int and type(card.get("position")) is int
                and pos["index"] == card["position"] == i
                and pos.get("name") == card.get("position_name") == name, f"塔罗第{i}个牌位不匹配")
        card_id = card.get("card_id")
        require(isinstance(card_id, str) and card_id in RWS_CARD_IDS
                and isinstance(card.get("name"), str) and bool(card["name"].strip()), f"塔罗第{i}张牌无效")
        require(card_id not in seen, "塔罗牌阵出现重复牌面")
        seen.add(card_id)
        orientation = card.get("orientation")
        require(orientation == "upright" or (orientation == "reversed" and policy == "mixed_50_50"),
                f"塔罗第{i}张牌正逆位无效")
    return cast_id, facts
