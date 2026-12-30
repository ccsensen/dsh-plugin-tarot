"""Per-cast schema instructions without rewriting generated report facts.

This JSON Schema is supplied as model input text. A provider is not assumed to
enforce it; the server must retain its independent structural/fact validation.
Historical policies use the unmodified model schema with constrained=False.
"""

from copy import deepcopy

from .report_policy import report_model

VERSION = "fixed-card-schema-1"
SCHEMA_VERSION = VERSION
SUPPORTED_VERSIONS = frozenset({VERSION, "fixed-card-schema-2"})
_FACT_FIELDS = ("card_id", "position", "orientation", "correspondence")


def _constrain_evidence(schema, card_ids, source_ids):
    """Visit reusable definitions and inline properties, preserving requirements."""
    if isinstance(schema, dict):
        properties = schema.get("properties", {})
        for field, allowed in (("card_ids", card_ids), ("source_refs", source_ids)):
            array = properties.get(field)
            if isinstance(array, dict):
                array["items"] = {**array.get("items", {}), "enum": deepcopy(allowed)}
                array["uniqueItems"] = True
        for child in schema.values():
            if isinstance(child, (dict, list)):
                _constrain_evidence(child, card_ids, source_ids)
    elif isinstance(schema, list):
        for child in schema:
            _constrain_evidence(child, card_ids, source_ids)


def _primary_refs(cards, knowledge, deck_profile, source_ids):
    """Schema 2 pins card-specific references from frozen evidence, never guesses."""
    source_by_id = {source["id"]: source for source in knowledge["sources"]}
    notes = knowledge.get("cards", [])
    by_id = {card.get("card_id"): card for card in notes}
    if len(by_id) != len(notes):
        raise ValueError("单牌知识身份重复，不能固定主来源")
    result = []
    for card in cards:
        cid = card["card_id"]
        if deck_profile == "thoth-v1":
            note = by_id.get(cid, {})
            ref = note.get("primary_source_ref")
            if (
                not isinstance(ref, str)
                or not ref.startswith("thoth:")
                or ref not in note.get("source_refs", [])
            ):
                raise ValueError("透特单牌主来源缺失或不匹配")
        else:
            ref = "waite:" + cid
        if ref not in source_ids or source_by_id[ref].get("card_id", cid) != cid:
            raise ValueError("单牌主来源不在实际白名单或不属于该牌")
        result.append(ref)
    if len(set(result)) != len(result):
        raise ValueError("不同单牌不能共用同一主来源条目")
    return result


def build_report_schema(
    facts, knowledge, *, version="2.0", followup=False, constrained=False, schema_version=VERSION
):
    """Return an independent schema copy; only the opted-in V2 schema is pinned.

    Initial reports have one ordered prefix item per actual card. Followups may
    select any actual original card facts; uniqueness and relative order remain
    independently validated by validate_report. Prose remains unconstrained
    beyond the original model's types and lengths.
    """
    if schema_version not in SUPPORTED_VERSIONS:
        raise ValueError("固定牌schema版本不可用，不能自动换版")
    deck_profile = facts.get("reading", {}).get("deck_profile", "rws-gd-v1")
    schema = deepcopy(report_model(version, followup, deck_profile).model_json_schema())
    if not constrained:
        return schema
    if version != "2.0":
        raise ValueError("固定牌事实schema仅适用于V2报告")
    cards = facts.get("cards", [])
    sources = knowledge.get("sources", [])
    max_cards = 15 if facts.get("reading", {}).get("deck_profile") == "thoth-v1" else 10
    if not 1 <= len(cards) <= max_cards or any(
        not all(field in card for field in _FACT_FIELDS) for card in cards
    ):
        raise ValueError("固定牌事实不完整，不能生成受约束schema")
    card_ids = [card["card_id"] for card in cards]
    source_ids = [source.get("id") for source in sources]
    if (
        any(not isinstance(value, str) or not value.strip() for value in card_ids + source_ids)
        or len(set(card_ids)) != len(card_ids)
        or not source_ids
        or len(set(source_ids)) != len(source_ids)
    ):
        raise ValueError("实际牌或来源白名单为空、重复或不合法")
    _constrain_evidence(schema, card_ids, source_ids)
    per_card = schema["properties"]["per_card"]
    original_item = deepcopy(per_card["items"])
    fixed_items = [
        {
            "allOf": [
                deepcopy(original_item),
                {"properties": {field: {"const": deepcopy(card[field])} for field in _FACT_FIELDS}},
            ]
        }
        for card in cards
    ]
    if schema_version == "fixed-card-schema-2":
        refs = _primary_refs(cards, knowledge, deck_profile, source_ids)
        for item, card, ref in zip(fixed_items, cards, refs):
            item["allOf"][1]["properties"].update(
                card_ids={"const": [card["card_id"]]}, source_refs={"const": [ref]}
            )
    per_card["minItems"] = 1 if followup else len(cards)
    per_card["maxItems"] = len(cards)
    if followup:
        per_card["items"] = {"anyOf": fixed_items}
    else:
        per_card["prefixItems"] = fixed_items
        per_card["items"] = False
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$comment"] = (
        schema_version + "; supplied as model instructions; server validation remains required"
    )
    return schema
