"""DeepSeek output is untrusted JSON; validate references against supplied evidence."""

import json
import re

from openai import AsyncOpenAI
from pydantic import ValidationError

from .element_analysis import ElementAdjacencyError, analyze_elements, validate_element_adjacency
from .errors import DomainError
from .models import Report
from .quality_method import (
    prompt_for,
    ADVICE_DIRECTION,
    READING_GUIDANCE,
    SYSTEM_PROMPT_QUALITY,
    SYSTEM_PROMPT_QUALITY_2,
    SYSTEM_PROMPT_QUALITY_3,
    SYSTEM_PROMPT_QUALITY_4,
    SYSTEM_PROMPT_QUALITY_5,
    SYSTEM_PROMPT_QUALITY_6,
    SYSTEM_PROMPT_QUALITY_7,
    SYSTEM_PROMPT_QUALITY_8,
    SYSTEM_PROMPT_THOTH,
    SYSTEM_PROMPT_THOTH_2,
    SYSTEM_PROMPT_THOTH_3,
    evidence_context,
)
from .report_policy import report_model, resolve_policy
from .assets import reading_copy

_COPY = reading_copy("advice")

PROMPT_VERSION = "gd-rws-report-1"


class ModelOutputError(ValueError):
    """Safe validation error retaining billing metadata, never provider response text."""

    def __init__(self, message, metadata):
        super().__init__(message)
        self.metadata = metadata


class ReportFactError(ValueError):
    """Only server-defined codes, paths and instructions, never generated values."""

    def __init__(self, code, path, hint):
        self.details = {"code": code, "path": list(path)}
        super().__init__(hint)


class DirectionMismatch(ValueError):
    def __init__(self, card, *, path, observed, attribution):
        self.path = list(path)
        self.observed = observed
        self.attribution = attribution
        self.related = []
        self.detailed = False
        self.position = card["position"]
        self.orientation = card["orientation"]
        label = "逆位" if self.orientation == "reversed" else "正位"
        super().__init__(f"第{self.position}位只解释{label}的原典和现代词，删除另一方向的对照。")


_DIRECTION = re.compile(r"正位|逆位")
_NEGATED = re.compile(r"(?:并非|不是|不等于|不代表|不能当作|不按|不解作|不作|并不意味着)(?:是|为)?$")


def _verified_advice(facts, elements):
    reading = facts.get("reading", {})
    return (reading.get("deck_profile", "rws-gd-v1") == "rws-gd-v1"
            and reading.get("template_id") == "situation_obstacle_advice"
            and bool(elements and elements.get("adjacent_positions"))
            and len(facts["cards"]) == 3)


def _direction_errors(report, facts):
    """Reject an explicit opposite reading. Other named cards keep their own direction."""
    cards = {c["card_id"]: c for c in facts["cards"]}
    for index, row in enumerate(report.get("per_card", [])):
        owner = cards.get(row.get("card_id"))
        if not owner:
            continue
        for key in ("text", "meaning", "position_effect", "application", "observation"):
            for clause in re.split(r"[，,。；;！？\n]", re.sub(r"\s+", "", row.get(key) or "")):
                for match in _DIRECTION.finditer(clause):
                    prefix = clause[:match.start()]
                    if _NEGATED.search(prefix):
                        continue
                    # A sentence may contrast two different positions in this spread.
                    card = max(cards.values(), key=lambda c: prefix.rfind(c["name"]))
                    named = card["name"] in prefix
                    if not named:
                        card = owner
                    label = "逆位" if card["orientation"] == "reversed" else "正位"
                    if match.group() != label:
                        # Distinguish an opposite meaning from a denial of that classification.
                        if (facts.get("reading", {}).get("template_id") == "situation_obstacle_advice"
                                and match.group() == "逆位" and prefix.endswith("不自动归为")
                                and clause[match.end():] in ("类型", "分类")):
                            continue
                        yield DirectionMismatch(
                            card, path=("per_card", index, key),
                            observed="reversed" if match.group() == "逆位" else "upright",
                            attribution="named_card" if named else "per_card",
                        )


def validate_directions(report, facts):
    error = next(_direction_errors(report, facts), None)
    if error:
        raise error


def _validate_reading(report, facts, elements):
    # Called only after the schema, card identities and references have passed.
    if not _verified_advice(facts, elements):
        validate_directions(report, facts)
        validate_element_adjacency(report, facts, elements)
        return
    errors = {}
    for error in _direction_errors(report, facts):
        error.detailed = True
        errors.setdefault((tuple(error.path), error.position), error)
    if not errors:
        validate_element_adjacency(report, facts, elements)
        return
    first, *others = errors.values()
    try:
        validate_element_adjacency(report, facts, elements)
    except ElementAdjacencyError as error:
        others.append(error)
    first.related = others
    raise first


def safe_output_failure(error):
    """Persist useful failure classes, never raw output, inputs or exception strings."""
    if isinstance(error, ReportFactError):
        return error.details
    if isinstance(error, ElementAdjacencyError):
        return {"code": "INVALID_ELEMENT_ADJACENCY", **error.details}
    if isinstance(error, DirectionMismatch):
        detail = {"code": "INVALID_CARD_DIRECTION", "position": error.position, "orientation": error.orientation}
        if error.detailed:
            detail.update(path=error.path, observed=error.observed, attribution=error.attribution)
            if error.related:
                detail["related"] = [safe_output_failure(e) for e in error.related]
        return detail
    if isinstance(error, ValidationError):
        issues = []
        allowed = {
            "direct_answer",
            "per_card",
            "card_id",
            "position",
            "orientation",
            "correspondence",
            "card_ids",
            "source_refs",
            "meaning",
            "position_effect",
            "application",
            "observation",
            "actions",
            "text",
            "rationale",
            "completion_check",
            "conditions",
            "limitations",
            "overview",
            "synthesis",
            "kabbalah",
            "status",
            "explanation",
            "claims",
            "blind_spots",
            "closing",
            "relation_to_previous",
            "report_version",
            "kind",
            "summary",
            "combinations",
            "tree_relations",
            "conclusions",
        }
        for item in error.errors(include_input=False, include_context=False)[:20]:
            loc = [
                part if isinstance(part, int) or part in allowed else "extra_field" for part in item["loc"]
            ]
            issues.append({"path": loc, "type": item["type"]})
        return {"code": "REPORT_SCHEMA_INVALID", "fields": issues}
    if isinstance(error, ModelOutputError):
        if error.metadata.get("finish_reason") == "length":
            return {"code": "MODEL_OUTPUT_TRUNCATED"}
        return {"code": "MODEL_RESPONSE_INVALID"}
    messages = {
        "首次解读必须按原牌序解释全部牌": "CARD_ORDER_OR_COUNT_MISMATCH",
        "追问相关牌必须是原阵不重复的有序子集": "FOLLOWUP_CARD_SUBSET_INVALID",
        "单牌事实与原牌阵不一致": "CARD_FACT_MISMATCH",
        "单牌必须关联自身及其Waite条目": "PER_CARD_SOURCE_MISMATCH",
        "单牌必须关联自身及其透特资料条目": "PER_CARD_SOURCE_MISMATCH",
        "透特资料条目必须对应分析条目关联的牌": "THOTH_CARD_REFERENCE_MISMATCH",
        "透特报告不能引用其他牌组来源": "DECK_SOURCE_MISMATCH",
        "单牌引用必须逐字采用自身牌ID与主来源常量数组": "PER_CARD_REFERENCE_MISMATCH",
        "组合分析至少关联两张不同实际牌": "COMBINATION_TOO_FEW_CARDS",
        "引用了本次未提供的牌或来源": "UNKNOWN_CARD_OR_SOURCE",
        "牌和来源引用不得重复": "DUPLICATE_REFERENCE",
        "Waite引用必须对应分析条目关联的牌": "WAITE_CARD_REFERENCE_MISMATCH",
        "现代牌义条目必须对应分析条目关联的牌": "MODERN_CARD_REFERENCE_MISMATCH",
        "限制说明不能为空或过长": "LIMITATION_INVALID",
    }
    return {
        "code": messages.get(
            str(error),
            "REPORT_CONTENT_GUARD"
            if str(error).startswith("REPORT_QUALITY_GUARD:")
            else "REPORT_VALIDATION_FAILED",
        )
    }


SYSTEM_PROMPT = prompt_for("gd-rws-report-1")


def validate_report_v1(raw, facts, knowledge, *, element_analysis=None):
    report = Report.model_validate(raw)
    drawn = facts["cards"]
    if len(report.per_card) != len(drawn):
        raise ReportFactError("CARD_ORDER_OR_COUNT_MISMATCH", ("per_card",),
                              f"每张实际抽出的牌都必须被解释，按原序共 {len(drawn)} 项。")
    allowed_cards = {c["card_id"] for c in drawn}
    allowed_sources = {s["id"] for s in knowledge["sources"]}
    for index, (item, card) in enumerate(zip(report.per_card, drawn)):
        path = ("per_card", index)
        for key in ("card_id", "position", "orientation", "correspondence"):
            if getattr(item, key) != card[key]:
                code = "CARD_CORRESPONDENCE_MISMATCH" if key == "correspondence" else "CARD_FACT_MISMATCH"
                raise ReportFactError(code, (*path, key),
                                      f"逐字复制 input.per_card_template[{index}].{key}，不得改写。")
        if item.card_id not in item.card_ids:
            raise ReportFactError("PER_CARD_ID_MISSING", (*path, "card_ids"), "单牌解释引用必须包含该牌")
        if "waite:" + item.card_id not in item.source_refs:
            raise ReportFactError("PER_CARD_SOURCE_MISMATCH", (*path, "source_refs"),
                                  "单牌解释必须引用该牌提供的原典条目，格式为 waite:本牌ID。")
    for section in ("per_card", "combinations", "tree_relations", "conclusions", "actions"):
        for index, claim in enumerate(getattr(report, section)):
            for key, allowed in (("card_ids", allowed_cards), ("source_refs", allowed_sources)):
                seen = set()
                for offset, value in enumerate(getattr(claim, key)):
                    path = (section, index, key, offset)
                    if value not in allowed:
                        hint = ("仅引用 facts.cards 中的 card_id。" if key == "card_ids"
                                else "仅引用 knowledge.sources 内已有的 id，不编造来源。")
                        raise ReportFactError("UNKNOWN_CARD_OR_SOURCE", path, hint)
                    if value in seen:
                        raise ReportFactError("DUPLICATE_REFERENCE", path, "同一条目的引用不得重复。")
                    seen.add(value)
    result = report.model_dump()
    _validate_reading(result, facts, element_analysis or analyze_elements(facts, knowledge))
    return result


SYSTEM_PROMPT_V2 = prompt_for("gd-rws-report-2")


SYSTEM_PROMPT_V2_1 = (
    prompt_for("gd-rws-report-2.1")
)


def validate_report(
    raw,
    facts,
    knowledge,
    *,
    version=None,
    followup=False,
    guard_version=None,
    followup_statement=None,
    quality_checks=None,
    element_analysis=None,
    schema_version=None,
):
    version = version or raw.get("report_version", "1.0")
    thoth = facts.get("reading", {}).get("deck_profile") == "thoth-v1"
    if thoth and version != "2.0":
        raise ValueError("透特牌组仅支持V2报告")
    if version == "1.0":
        return validate_report_v1(raw, facts, knowledge, element_analysis=element_analysis)
    report = report_model(version, followup, "thoth-v1" if thoth else "rws-gd-v1").model_validate(raw)
    drawn = facts["cards"]
    if thoth and any(c["orientation"] != "upright" or not c["card_id"].startswith("thoth:") for c in drawn):
        raise ValueError("透特牌面身份或方向不一致")
    source_cards = {c["card_id"]: c for c in knowledge.get("cards", [])}
    by_id = {c["card_id"]: c for c in drawn}
    items = report.per_card
    expected = [c["card_id"] for c in drawn]
    actual = [c.card_id for c in items]
    if not followup and actual != expected:
        raise ValueError("首次解读必须按原牌序解释全部牌")
    if followup and (len(set(actual)) != len(actual) or actual != [c for c in expected if c in actual]):
        raise ValueError("追问相关牌必须是原阵不重复的有序子集")
    for item in items:
        card = by_id.get(item.card_id)
        if not card or (item.position, item.orientation, item.correspondence) != (
            card["position"],
            card["orientation"],
            card["correspondence"],
        ):
            raise ValueError("单牌事实与原牌阵不一致")
        primary_ref = (
            source_cards.get(item.card_id, {}).get("primary_source_ref") if thoth else "waite:" + item.card_id
        )
        if item.card_id not in item.card_ids or not primary_ref or primary_ref not in item.source_refs:
            raise ValueError("单牌必须关联自身及其透特资料条目" if thoth else "单牌必须关联自身及其Waite条目")
        if schema_version == "fixed-card-schema-2" and (
            item.card_ids != [item.card_id] or item.source_refs != [primary_ref]
        ):
            raise ValueError("单牌引用必须逐字采用自身牌ID与主来源常量数组")
    claims = [report.direct_answer, *items, *report.actions, *report.conditions]
    if followup:
        claims.append(report.relation_to_previous)
    else:
        claims += [
            report.overview,
            report.closing,
            *report.synthesis,
            *report.kabbalah.claims,
            *report.blind_spots,
        ]
        if any(len(set(item.card_ids)) < 2 for item in report.synthesis):
            raise ValueError("组合分析至少关联两张不同实际牌")
    allowed_sources = {s["id"] for s in knowledge["sources"]}
    bound_sources = {
        card["primary_source_ref"]: cid
        for cid, card in source_cards.items()
        if card.get("primary_source_ref")
    }
    bound_sources.update(
        {source["id"]: source["card_id"] for source in knowledge["sources"] if source.get("card_id")}
    )
    for claim in claims:
        if not set(claim.card_ids) <= by_id.keys() or not set(claim.source_refs) <= allowed_sources:
            raise ValueError("引用了本次未提供的牌或来源")
        if len(set(claim.card_ids)) != len(claim.card_ids) or len(set(claim.source_refs)) != len(
            claim.source_refs
        ):
            raise ValueError("牌和来源引用不得重复")
        if any(ref.startswith("waite:") and ref[6:] not in claim.card_ids for ref in claim.source_refs):
            raise ValueError("Waite引用必须对应分析条目关联的牌")
        if any(
            ref.startswith("modern:tarot-mcp:") and ref.split(":", 2)[2] not in claim.card_ids
            for ref in claim.source_refs
        ):
            raise ValueError("现代牌义条目必须对应分析条目关联的牌")
        if thoth:
            if any(ref.startswith(("waite:", "modern:tarot-mcp")) for ref in claim.source_refs):
                raise ValueError("透特报告不能引用其他牌组来源")
            if any(
                bound_sources.get(ref) and bound_sources[ref] not in claim.card_ids
                for ref in claim.source_refs
            ):
                raise ValueError("透特资料条目必须对应分析条目关联的牌")
    if any(not value.strip() or len(value) > 600 for value in report.limitations):
        raise ValueError("限制说明不能为空或过长")
    result = report.model_dump()
    if not thoth:
        _validate_reading(result, facts, element_analysis or analyze_elements(facts, knowledge))
    if guard_version:
        from .report_guard import check_report

        audit = check_report(
            result, facts, knowledge, followup_statement=followup_statement, version=guard_version
        )
        if quality_checks is not None:
            quality_checks.append(audit)
        if audit["errors"]:
            hints = [f"{e['code']}:{e['path']}:{e['message']}" for e in audit["errors"][:6]]
            raise ValueError("REPORT_QUALITY_GUARD: " + "; ".join(hints))
    return result


PROMPTS = {
    "gd-rws-report-1": SYSTEM_PROMPT,
    "gd-rws-report-2": SYSTEM_PROMPT_V2,
    "gd-rws-report-2.1": SYSTEM_PROMPT_V2_1,
    "gd-rws-report-2.2": SYSTEM_PROMPT_QUALITY,
    "gd-rws-report-2.3": SYSTEM_PROMPT_QUALITY_2,
    "gd-rws-report-2.4": SYSTEM_PROMPT_QUALITY_3,
    "gd-rws-report-2.5": SYSTEM_PROMPT_QUALITY_4,
    "gd-rws-report-2.6": SYSTEM_PROMPT_QUALITY_5,
    "gd-rws-report-2.7": SYSTEM_PROMPT_QUALITY_6,
    "gd-rws-report-2.8": SYSTEM_PROMPT_QUALITY_7,
    "thoth-report-1": SYSTEM_PROMPT_THOTH,
    "thoth-report-2": SYSTEM_PROMPT_THOTH_2,
    "thoth-report-3": SYSTEM_PROMPT_THOTH_3,
    "gd-rws-report-2.9": SYSTEM_PROMPT_QUALITY_8,
}


def _layout_instructions(context):
    """Expose only rules supported by this spread, without modifying saved evidence."""
    elements = context.get("element_analysis")
    if not elements:
        return context, ""
    if not elements["adjacent_positions"]:
        notes = context["knowledge"]
        rules = notes.get("element_rules", {})
        notes = {**notes, "element_rules": {"enabled": False, "source_ref": rules.get("source_ref"),
                                            "scope": _COPY["single"]}}
        prompt = READING_GUIDANCE["no_adjacency"]
        if context["facts"]["reading"]["template_id"] == "decision_ab_5":
            prompt += READING_GUIDANCE["decision"]
        return {**context, "knowledge": notes}, prompt
    prompt = READING_GUIDANCE["adjacency"]
    if context.get("followup"):
        prompt += READING_GUIDANCE["followup"]
    return context, prompt


def _advice_instructions(context):
    """Bind the model's three semantic links to the verified layout, without mutating snapshots."""
    facts = context["facts"]
    elements = context.get("element_analysis")
    combinations = context.get("card_combinations")
    if "followup" in context or not combinations or not _verified_advice(facts, elements):
        return ""
    edges = {frozenset(pair) for pair in elements["adjacent_positions"]}
    labels = []
    for card in facts["cards"]:
        direction = "正位" if card["orientation"] == "upright" else "逆位"
        labels.append(f"第{card['position']}位{card['position_name']} {card['name']}{direction} ({card['card_id']})")
    pairs = []
    for link in combinations["links"]:
        a, b = link["positions"]
        use = _COPY["pair"] if frozenset((a, b)) in edges else _COPY["pair_2"]
        pairs.append(f"{a}与{b} {link['focus']}，{use}")
    return (
        "\n本盘逐牌约束：" + "；".join(labels) + ADVICE_DIRECTION + "；".join(pairs) + READING_GUIDANCE["advice_elements"]
    )


class DeepSeek:
    def __init__(self, settings):
        self.settings = settings
        self.client = AsyncOpenAI(
            api_key=settings.api_key.get_secret_value() or "not-configured",
            base_url=settings.base_url,
            max_retries=0,
            timeout=105,
        )

    async def generate(self, context, repair=None):
        if not self.settings.api_key.get_secret_value():
            raise DomainError("MODEL_NOT_CONFIGURED", "未配置TAROT_PLUGIN_API_KEY；原牌阵保留，可配置后重试", 503)
        selected = resolve_policy(context.get("generation_policy"))
        version = selected["report_version"]
        thoth = context.get("facts", {}).get("reading", {}).get("deck_profile") == "thoth-v1"
        if thoth != (selected.get("method_profile") == "thoth-symbolic-v1"):
            raise DomainError("REPORT_POLICY_UNSUPPORTED", "报告方法与冻结牌组不一致", 409)
        if selected.get("features_version") in {"gd-rws-features-2", "thoth-features-1", "thoth-features-2"}:
            context = {**context, "evidence_context": evidence_context(context)}
        from .report_schema import build_report_schema

        schema = build_report_schema(
            context["facts"],
            context["knowledge"],
            version=version,
            followup="followup" in context,
            constrained=selected.get("schema_version") in {"fixed-card-schema-1", "fixed-card-schema-2"},
            schema_version=selected.get("schema_version", "fixed-card-schema-1"),
        )
        prompt = PROMPTS[selected["prompt_version"]]
        if version == "1.0" and self.settings.structured_json_gateway:
            prompt += (
                "\n紧凑输出完整 JSON，避免重复。summary 约100字，每张牌的 text 约80至120字。"
                "三张现状阻碍建议阵的 combinations 分三项写清三对关系，其他阵选最相关的1至3组。"
                "tree_relations、conclusions 各1至2项，actions 2至3项，每项 text 不超过100字。"
                "以上各项均为含 text、card_ids、source_refs 的对象，limitations 为简短字符串数组。"
                "只引用 knowledge.sources 中的 id，不省略任何必填字段。"
            )
        if context.get("orientation_analysis"):
            prompt += READING_GUIDANCE["orientation"]
        context, layout_prompt = _layout_instructions(context)
        prompt += layout_prompt
        elements = context.get("element_analysis")
        if version == "1.0" and elements and not elements["adjacent_positions"]:
            prompt += READING_GUIDANCE["tree"]
        cards = context["facts"].get("cards") if version == "1.0" and not thoth else None
        if cards:
            # The provider copies a short reference instead of transcribing long frozen tables.
            rows = [{**{k: card[k] for k in ("card_id", "position", "orientation")},
                     "correspondence": {"ref": card["card_id"]},
                     "card_ids": [card["card_id"]], "source_refs": ["waite:" + card["card_id"]]}
                    for card in cards]
            schema["$defs"]["CardInterpretation"]["properties"]["correspondence"] = {
                "type": "object", "required": ["ref"], "additionalProperties": False,
                "properties": {"ref": {"enum": [card["card_id"] for card in cards]}},
            }
            context = {**context, "per_card_template": rows}
            prompt += (f"\n本次 per_card 严格按 input.per_card_template 的 {len(rows)} 项原序逐项复制，"
                       "每项只补写 text。correspondence 只复制模板中本牌的 ref，不要抄写或改写原始对应表。"
                       "追问也须保留全部牌，仅在相关牌上展开。其他条目的引用各自去重。")
        if context.get("card_combinations"):
            prompt += READING_GUIDANCE["combinations"]
            if context["facts"]["reading"]["template_id"] == "situation_obstacle_advice":
                prompt += READING_GUIDANCE["three_positions"]
        advice = _advice_instructions(context) if version == "1.0" else ""
        prompt += advice
        messages = [
            {"role": "system", "content": prompt},
            {
                "role": "user",
                "content": json.dumps({"input": context, "output_schema": schema}, ensure_ascii=False),
            },
        ]
        if repair:
            if advice:
                repair += "。按提示修正出错字段，保留其余正确事实、引用和三组组合。整份报告仍须遵守本盘逐牌与组合约束"
            messages.append(
                {"role": "user", "content": f"上次输出未通过校验：{repair}。重新输出符合Schema和事实的JSON。"}
            )
        effort = selected.get("reasoning_effort", self.settings.effort)
        max_tokens = selected.get("max_output_tokens", self.settings.max_tokens)
        request = {
            "model": self.settings.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }
        if self.settings.structured_json_gateway:
            request["stream"] = False
            request["temperature"] = 0.0
            request["extra_body"] = {"thinking": {"type": "disabled"}}
        else:
            request["reasoning_effort"] = effort
            request["extra_body"] = {"thinking": {"type": "enabled"}}
        result = await self.client.chat.completions.create(**request)
        metadata = {
            "requested_model": self.settings.model,
            "requested_reasoning_effort": None if self.settings.structured_json_gateway else effort,
            "max_output_tokens": max_tokens,
            "returned_model": result.model,
            "usage": result.usage.model_dump() if result.usage else None,
            "prompt_version": selected["prompt_version"],
            "response_id": result.id,
            "finish_reason": result.choices[0].finish_reason
            if result.choices
            and result.choices[0].finish_reason
            in {"stop", "length", "content_filter", "tool_calls", "function_call"}
            else "other",
        }
        if advice:
            metadata["advice_constraints"] = "rws-advice-1"
        if metadata["finish_reason"] == "length":
            raise ModelOutputError(
                "输出达到长度上限。缩短每段文字，合并重复分析，保留全部牌、必填字段、对应和引用，完整闭合JSON",
                metadata,
            )
        if not result.choices or result.choices[0].finish_reason != "stop":
            raise ModelOutputError("模型输出未正常完成，不能发布截断报告", metadata)
        content = result.choices[0].message.content or ""
        if len(content.encode()) > 100_000:
            raise ModelOutputError("报告超过长度限制", metadata)
        try:
            raw = json.loads(content)
        except json.JSONDecodeError:
            raise ModelOutputError("模型输出不是有效JSON对象", metadata) from None
        if not isinstance(raw, dict):
            raise ModelOutputError("模型输出必须是JSON对象", metadata)
        if cards and isinstance(raw.get("per_card"), list):
            # A reference is valid only for the exact card at this position and orientation.
            # Missing, mixed or mismatched fields still fail independent report validation.
            for item, card in zip(raw["per_card"], cards):
                if (isinstance(item, dict) and item.get("correspondence") == {"ref": card["card_id"]}
                        and all(item.get(key) == card[key] for key in ("card_id", "position", "orientation"))):
                    item["correspondence"] = card["correspondence"]
        return raw, metadata

    async def close(self):
        await self.client.close()
