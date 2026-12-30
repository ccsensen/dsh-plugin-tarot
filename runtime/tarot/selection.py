"""Choose a spread before drawing. Only ambiguous requests need the optional model."""
import asyncio
import json
import re
import unicodedata

from .contract import TEMPLATES
from .errors import QueryError
from .assets import reading_copy

_COPY = reading_copy("selection")

DEFAULT_TEMPLATE = "celtic_10"

SYSTEM_PROMPT = _COPY["prompt"]


async def choose_template(model, question, context, *, factors):
    if hasattr(model, "client"):
        try:
            out = await asyncio.wait_for(model.client.chat.completions.create(
                model=model.settings.model, max_tokens=128,
                messages=[{"role":"system", "content":SYSTEM_PROMPT},
                          {"role":"user", "content":json.dumps(dict(question=question,
                           context=context[:1000], factors=factors), ensure_ascii=False)}],
                response_format={"type":"json_object"}), timeout=8)
            value = json.loads(out.choices[0].message.content)["template_id"]
            if value in TEMPLATES and value != "decision_ab_5":
                return value, "page_model"
        except Exception:
            pass
    return DEFAULT_TEMPLATE, "tool_default_complex"


def _option_key(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in text if not c.isspace() and unicodedata.category(c)[0] not in "PS")


def _options(reading):
    """Only extract a simple, explicit binary choice. Never generate the missing alternative."""

    a, b = (reading[k].strip() for k in ("option_a", "option_b"))
    question = reading["question"].strip().rstrip("？?")
    named = reading["template_id"]
    if named not in (None, "decision_ab_5"):
        if a or b:
            raise QueryError("只有选择比较阵可以携带 A/B 方案", code="INVALID_INPUT")
        return
    if question.count("还是") > 1 or re.search(
        r"(?:三|四|五|[3-9])个?(?:方案|选项|选择)|、[^，。]+还是"
        r"|(?:比较|对比)[^，。！？]+、[^，。！？]+[、和与或][^，。！？]+", question
    ):
        raise QueryError("请先明确要比较的两个方案", code="TAROT_OPTIONS_REQUIRED")
    # The caller may send only the verbatim question. A missing alternative
    # must not turn an explicit comparison into a single-topic reading.
    normalized = unicodedata.normalize("NFKC", question)
    labels = re.findall(r"(?:方案|选项)\s*([A-C])", normalized, re.I)
    if len({key.upper() for key in labels}) > 2:
        raise QueryError("请先明确要比较的两个方案", code="TAROT_OPTIONS_REQUIRED")
    missing = re.search(
        r"(?:没有|没|未|缺少|缺失|不提供|暂无|未定)\s*(?:给出|提供|明确|确定|想好)?\s*(?:方案|选项)\s*[AB]"
        r"|(?:方案|选项)\s*[AB]\s*(?:为|是|:)?\s*(?:还没|没有|未定|待定|暂缺|未知|未提供)", normalized, re.I)
    if missing:
        raise QueryError("请先补充缺少的方案，再比较 A 和 B", code="TAROT_OPTIONS_REQUIRED")
    if not a and not b and labels:
        options = re.findall(r"(?:方案|选项)\s*([AB])\s*(?:为|是|:)\s*([^,。;!?、]+)", normalized, re.I)
        if len(labels) == len(options) == 2 and {key.upper() for key, _ in options} == {"A", "B"}:
            pair = {key.upper(): value.strip() for key, value in options}
            a, b = pair["A"], pair["B"]
        elif len(labels) > 1 or re.search(r"如何选|怎么选|比较|对比|二选一|选哪个", question):
            raise QueryError("请先明确要比较的两个方案", code="TAROT_OPTIONS_REQUIRED")
    if not a and not b:
        # Exclude adverbs and confirmation questions.
        clause = re.split(r"[，,。；]", question)[-1]
        match = re.fullmatch(r"(?:我应该|我该|应该|请问|选择|选)?([^！？、?]+?)还是([^！？、?]+)", clause)
        if (match and match[1] not in ("我", "他", "她", "我们", "现在", "最近", "我最近")
                and not match[2].startswith(("想", "觉得", "希望", "喜欢", "会不会"))
                and not match[2].endswith(("吗", "么"))):
            a, b = (s.strip() for s in match.groups())
        elif named is None:
            return
    keys = [_option_key(v) for v in (a, b)]
    if (keys[0] == keys[1] or any(not key or re.fullmatch(r"(?:选项|方案|选择|option)?(?:[ab12]|一|二)", key)
                                  for key in keys) or max(len(a), len(b)) > 1000):
        raise QueryError("选择比较阵需要两个不同的具体方案，请补充 A 和 B", code="TAROT_OPTIONS_REQUIRED")
    reading.update(option_a=a, option_b=b)


_PROJECT_CONSTRAINTS = (
    ("人力配置", r"(?:人力|人员|人手|用工)(?!(?:资源)?的?(?:成本|费用|预算))"),
    ("交付进度", r"工期|交期|排期|交付(?:时间|日期|期限|周期|进度|节点)|截止(?:时间|日期)"),
    ("成本预算", r"成本|预算|费用|经费|资金"),
    ("客户诉求", r"(?:客户|甲方)(?:的)?(?:需求|要求|诉求|冲突|分歧|期望|预期|投诉)"),
)


def _coordination_constraints(question: str) -> list[str]:
    """Count distinct constraints only in the current request, never in background text."""
    text = unicodedata.normalize("NFKC", question).strip().rstrip("。!?")
    clause = re.split(r"[。!?;\n]", text)[-1]
    clause = re.sub(r"\s+", "", clause)
    if not re.search(r"(?:^|如何|怎样|怎么|能否|该|需要|帮我|请|想)(?:更好地?|合理|有效)?"
                     r"(?:统筹|协调|平衡|权衡|兼顾)(?!员|岗|能力|性)", clause):
        return []
    # Leave quoted examples, exclusions and single-focus requests to the semantic chooser.
    if re.search(r"[\"'“”‘’「」『』]|无需|不(?:用|必|要|需要|想|考虑|涉及|含|是|再|打算|管|纳入|在考虑范围)|"
                 r"排除|忽略|撇开|只(?:问|看|考虑|关注)", clause):
        return []
    return [label for label, pattern in _PROJECT_CONSTRAINTS if re.search(pattern, clause)]


async def select_spread(model, reading, window, source, *, inherited=False, fallback=None):
    """Return the decision and its evidence; resolved options travel with the vendor request."""
    q = reading["question"]
    scene = reading["scene"]
    if not inherited:
        _options(reading)
    count = sum(bool(reading[k]) for k in ("option_a", "option_b"))
    timeline = bool(re.search(r"过去.{0,16}(?:未来|以后|将来)|前因后果|发展历程", q))
    trend = bool(re.search(r"趋势|走势|演变|变化过程|如何发展|怎么发展|发展走向", q))
    pair = bool(re.search(r"双方|我们俩|两人|彼此|我们(?:之间|的关系|的感情)|我(?:和|与|跟).{1,12}(?:关系|相处|发展|复合|合作|感情)", q))
    if not pair:
        pair = bool(re.search(
            r"我(?:该|应该|怎样|如何|怎么)?(?:和|与|跟)[^，。？！,!?]{1,12}(?:沟通|协商|磨合|化解分歧|信任)", q))
    if not pair and scene in ("relationship", "cooperation"):
        pair = bool(re.search(r"双方|我们俩|两人|彼此|我(?:和|与|跟).{1,10}(?:关系|相处|合作|交往)", reading["context"]))
    complex_issue = bool(re.search(r"复杂|多因素|综合分析|全局|全面分析|多方面|内外因素", q))
    if re.search(r"兼顾|权衡|综合考虑|同时考虑", q) and re.search(r"[、和与及]", q):
        complex_issue = True
    reflection = bool(re.search(r"内在探索|自我审视|内在成长|自我探索|内在模式|探索自我", q))
    general = bool(re.search(r"现状|阻碍|建议|怎么办|怎么样|如何改善|如何推进|近况|怎么做", q))
    subject = "two_parties" if pair else "self" if "我" in q else "unspecified"
    if not pair and re.search(r"他|她|对方|朋友|同事|家人", q):
        subject = "other"
    factors = {
        "scene": scene, "subject": subject,
        "time_range": window, "option_count": count,
        "complexity": "complex" if complex_issue else "unspecified",
        "purpose": ("choice" if count == 2 else "timeline" if timeline else "reflection" if reflection
                    else "relationship" if pair else "trend" if trend else "situation" if general else "unspecified"),
    }
    template = reading["template_id"]
    if template:
        reason = _COPY["inherited"] if inherited or source == "original_cast" else _COPY["specified"]
    else:
        source = "selection_rules"
        if count == 2:
            template, reason = "decision_ab_5", _COPY["binary"]
        elif timeline:
            template, reason = "past_present_future", _COPY["timeline"]
        elif reflection:
            template, reason = "sephiroth_10", _COPY["reflection"]
        elif pair:
            template, reason = "relationship_7", _COPY["relationship"]
        elif complex_issue:
            template, reason = "celtic_10", _COPY["complex"]
        elif trend and (window or re.search(r"趋势|走势|演变|变化过程", q)):
            template, reason = "past_present_future", _COPY["trend"]
        elif general or (window and scene in ("career", "action", "short_term")):
            template, reason = "situation_obstacle_advice", _COPY["situation"]
        elif len(constraints := _coordination_constraints(q)) >= 3:
            factors["complexity"] = "complex"
            template, reason = "celtic_10", _COPY["coordination"] + "、".join(constraints)
        else:
            template, source = fallback or await choose_template(model, q, reading["context"], factors=factors)
            reason = _COPY["model"] if source == "page_model" else _COPY["fallback"]
    reading["template_id"] = template
    return source, {"template_id": template, "reason": reason, "factors": factors}
