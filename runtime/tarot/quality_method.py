"""Explicit project adoption, not a claim of professional certification."""

from copy import deepcopy

from .assets import load_json

_QUALITY = load_json("rules/quality-method.json")
METHOD_ID = _QUALITY["source"]["id"]
METHOD = _QUALITY["method"]
_PROMPTS = load_json("interpretation/prompts.json")


def prompt_for(version):
    """Compose only the increments belonging to the requested prompt family."""
    for family in _FAMILIES:
        if version in family:
            return "".join(_PROMPTS[key] for key in family[:family.index(version) + 1])
    raise KeyError(version)


_FAMILIES = load_json("sources/provenance.json")["prompt_series"]
ADVICE_DIRECTION = _PROMPTS["advice_direction"]
READING_GUIDANCE = _PROMPTS


def upgrade_pack(pack):
    """Derive a new content-addressed pack without overwriting its parent."""
    from .store import digest

    if pack.get("quality_method", {}).get("version") == METHOD["version"]:
        return deepcopy(pack)
    result = deepcopy(pack)
    result["parent_knowledge_sha256"] = digest(pack)
    result["quality_method"] = deepcopy(METHOD)
    sources = {s["id"]: s for s in result["sources"]}
    original = sources["modern:tarot-mcp"]
    for card in result["cards"]:
        ref = "modern:tarot-mcp:" + card["id"]
        result["sources"].append(
            {
                **original,
                "id": ref,
                "card_id": card["id"],
                "locator": f"cards[id={card['id']}].zh.keywords; modern auxiliary only",
            }
        )
        card["source_refs"] = [ref if r == "modern:tarot-mcp" else r for r in card["source_refs"]]
    result["sources"].append(deepcopy(_QUALITY["source"]))
    return result


def evidence_context(context):
    reading = context["facts"]["reading"]
    return {
        "user_statements": {k: reading.get(k, "") for k in ("question", "context", "option_a", "option_b")},
        "followup_statement": context.get("followup"),
        "status": "verbatim_user_statements_not_independently_verified",
        "card_facts": "facts.cards 是固定牌面；不证明现实事件。",
        "prior_reports": "既往模型解释不是用户证实的背景；新补充可否定旧假设。",
    }


SYSTEM_PROMPT_QUALITY = prompt_for("gd-rws-report-2.2")
SYSTEM_PROMPT_QUALITY_2 = prompt_for("gd-rws-report-2.3")
SYSTEM_PROMPT_QUALITY_3 = prompt_for("gd-rws-report-2.4")
SYSTEM_PROMPT_QUALITY_4 = prompt_for("gd-rws-report-2.5")
SYSTEM_PROMPT_QUALITY_5 = prompt_for("gd-rws-report-2.6")
SYSTEM_PROMPT_QUALITY_6 = prompt_for("gd-rws-report-2.7")
SYSTEM_PROMPT_QUALITY_7 = prompt_for("gd-rws-report-2.8")
SYSTEM_PROMPT_THOTH = prompt_for("thoth-report-1")
SYSTEM_PROMPT_THOTH_2 = prompt_for("thoth-report-2")
SYSTEM_PROMPT_THOTH_3 = prompt_for("thoth-report-3")
SYSTEM_PROMPT_QUALITY_8 = prompt_for("gd-rws-report-2.9")
