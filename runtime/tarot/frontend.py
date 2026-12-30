"""Project the Tarot tool response into the six-spread, five-page UI contract."""
from __future__ import annotations

from typing import Any


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return str(value.get("text") or value.get("summary") or "")
    return ""


def build_frontend(original: dict[str, Any], *, history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    facts = original.get("facts") or {}
    reading = facts.get("reading") or {}
    cards = facts.get("cards") or []
    report = original.get("report") or {}
    metadata = original.get("metadata") or {}
    recovery = original.get("recovery") or {}
    tree_relations = report.get("tree_relations") or []
    kabbalah = report.get("kabbalah")
    if kabbalah is None and tree_relations:
        kabbalah = {
            "status": "supported",
            "explanation": "本次实际抽牌的结构对应关系。",
            "claims": tree_relations,
        }
    return {
        "schema_version": "tarot_frontend_v1",
        "status": original.get("status") or "failed",
        "cast_id": original.get("cast_id") or facts.get("cast_id"),
        "question": str(metadata.get("current_question") or reading.get("question") or ""),
        "source": metadata.get("source") or "standalone",
        "session_id": metadata.get("session_id"),
        "created_at": facts.get("created_at"),
        "reused": metadata.get("reused") is True,
        "cache_expires_at": metadata.get("cache_expires_at"),
        "time_range": metadata.get("time_range"),
        "time_range_inherited": bool(metadata.get("time_range_inherited")),
        "trend_guidance": metadata.get("trend_guidance"),
        "overview": {
            "title": "塔罗占卜",
            "spread_name": (facts.get("spread") or {}).get("name"),
            "template_id": reading.get("template_id"),
            "card_count": len(cards),
            "selection_source": metadata.get("selection_source"),
            **({"spread_selection": metadata["spread_selection"]} if metadata.get("spread_selection") else {}),
            "summary": _text(report.get("direct_answer")) or _text(report.get("overview")) or _text(report.get("summary")),
            "operation_status": original.get("status"),
        },
        "spread": {
            **(facts.get("spread") or {}),
            "template_id": reading.get("template_id"),
            "card_count": len(cards),
            "cards": cards,
            "orientation_policy": reading.get("orientation_policy"),
            "random_method": facts.get("random_method"),
        },
        "interpretation": {
            **{key: metadata[key] for key in ("card_combinations", "element_analysis", "orientation_analysis")
               if metadata.get(key)},
            "direct_answer": report.get("direct_answer"),
            "overview": report.get("overview"),
            "per_card": report.get("per_card") or [],
            "synthesis": report.get("synthesis") or report.get("combinations") or [],
            "closing": report.get("closing"),
            "markdown": original.get("report_markdown"),
        },
        "advice": {
            "actions": report.get("actions") or [],
            "conditions": report.get("conditions") or report.get("conclusions") or [],
            "limitations": report.get("limitations") or [],
        },
        "evidence": {
            "cards": [
                {
                    "card_id": card.get("card_id"),
                    "position": card.get("position"),
                    "position_name": card.get("position_name"),
                    "name": card.get("name"),
                    "name_en": card.get("name_en"),
                    "orientation": card.get("orientation"),
                    "correspondence": card.get("correspondence") or {},
                    "display": card.get("display") or {},
                }
                for card in cards
            ],
            "kabbalah": kabbalah,
            "blind_spots": report.get("blind_spots") or [],
            "versions": facts.get("versions") or {},
            "source": "本次实际起盘与解析结果",
        },
        "error": original.get("error"),
        "recovery": {
            "cast_id": recovery.get("cast_id") or original.get("cast_id") or facts.get("cast_id"),
            "attempt_id": recovery.get("attempt_id"),
            "action": recovery.get("action"),
        } if recovery else None,
        "interpretation_history": history or [],
    }
