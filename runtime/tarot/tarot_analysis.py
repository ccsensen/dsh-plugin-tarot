"""Small, per-interpretation Tarot checks. They never replace the service's report."""
from __future__ import annotations

import logging

from . import tarot_time
from .errors import QueryError

logger = logging.getLogger(__name__)


async def selection(model, reading, window, source, warnings, *, inherited=False, structured=False):
    """Decide once. Run the recommendation on a copy so inferred options stay advisory."""
    from .selection import choose_template, select_spread

    candidate = dict(reading)
    if structured or inherited:
        source, selected = await select_spread(model, candidate, window, source, inherited=inherited)
        reading.update(candidate)
        return source, selected

    if not reading["template_id"]:
        reading["template_id"], source = await choose_template(model, reading["question"], reading["context"], factors={})
    template = reading["template_id"]
    if source == "original_cast" and template != "decision_ab_5" and reading["option_a"]:
        # Recast the original spread, evaluating inherited A/B options only as advice.
        candidate["template_id"] = None
    try:
        _, suggestion = await select_spread(model, candidate, window, source, fallback=(template, source))
    except QueryError as exc:
        # Keep invalid explicit options out of the local engine and its cache.
        if reading["option_a"] or reading["option_b"] or template == "decision_ab_5":
            raise
        warnings.append(f"{exc.code}：{exc}")
        return source, {"requires_clarification": True, "reason": str(exc)}
    except Exception:
        logger.warning("Tarot spread recommendation unavailable", exc_info=True)
        warnings.append("牌阵建议暂不可用，保留原选阵结果。")
        return source, None
    if candidate["option_a"] and candidate["option_b"]:
        suggestion.update(option_a=candidate["option_a"], option_b=candidate["option_b"])
        if template == "decision_ab_5":
            reading.update(option_a=candidate["option_a"], option_b=candidate["option_b"])
    return source, suggestion


def summarize(result, *, window, inherited, reading, followup, selection, reuse, warnings, integrity):
    """Reference the service's long analyses in-place rather than copying them again."""
    recommend = integrity["valid"] and reuse["reused"] and reuse["same_matter"] is True
    action = "review" if not integrity["valid"] else "reuse" if recommend else "draw_new"
    reuse = {**reuse, "recommended_reuse": recommend, "recommendation": action}
    analysis = {"reuse_check": reuse, "integrity": integrity,
                "time_range": window, "time_range_inherited": inherited,
                "trend_guidance": tarot_time.instruction(window)}
    applied = ["TR1", "TR2"]
    if selection is not None:
        actual = result["facts"].get("reading") or {}
        analysis["spread_selection"] = {**selection, "actual_template_id": actual.get("template_id")}
        applied.append("TR6")
    try:
        tarot_time.check_trend(result, window, reading=reading, followup=followup)
    except QueryError as exc:
        warnings.append(f"INVALID_TREND：{exc}。请按观察范围解读，不采信具体事件日期。")
        analysis["trend_check"] = {"valid": False, "reason": str(exc)}
        applied.append("TR3")
    except Exception:
        logger.warning("Tarot trend check unavailable", exc_info=True)
        warnings.append("趋势检查暂不可用，已保留原报告。")
    else:
        if result.get("report") or result.get("report_markdown"):
            analysis["trend_check"] = {"valid": True}
        applied.append("TR3")
    metadata = result.get("metadata") or {}
    for rule, key, field in (
        ("TR4", "card_combinations", "links"),
        ("TR5", "element_analysis", "centers"),
        ("TR7", "orientation_analysis", "cards"),
    ):
        value = metadata.get(key)
        if integrity["valid"] and isinstance(value, dict) and isinstance(value.get(field), list):
            analysis[key] = {"source": f"/original_json/metadata/{key}", "count": len(value[field])}
            applied.append(rule)
    return {
        "schema_version": "1.0", "rule_version": "1.0",
        "status": "partial" if warnings or len(applied) < 7 else "success",
        "applied_rules": sorted(applied), "analysis": analysis,
        **({"warnings": warnings} if warnings else {}),
    }
