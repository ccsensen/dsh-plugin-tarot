"""Versioned, bounded consistency checks for validated V2 report content.

This is not a semantic truth oracle or a replacement for professional review.
Only explicit contradictions and prohibited assertions block generation. Broader
background, readability and length checks remain review warnings. Findings carry
stable codes and paths, never excerpts of the user's or the model's text.
"""

from .guard_data import IMAGE_TERMS, POSITION_ALIASES

import re
from collections import Counter

VERSION = "tarot-report-guard-1"
GUARD_VERSION = VERSION

_NARRATIVE_FIELDS = {
    "text",
    "meaning",
    "position_effect",
    "application",
    "observation",
    "rationale",
    "completion_check",
    "explanation",
}
_ELEMENTS = {"火": "fire", "水": "water", "风": "air", "土": "earth"}
_POSITION_ALIASES = POSITION_ALIASES
_NEGATION = re.compile(
    r"(?:不代表|不意味着|不能认定|不能说|不可认定|无法认定|不能保证|不保证|"
    r"不要求|不必|无需|并非|未确认|不能断言|不要断言|不能据此认为|避免认定|避免认为|"
    r"不可保证|不应保证|不应认为|不能因为|不因|不要|不得|禁止)[^，。；！？]{0,25}$"
)
_CONDITION = re.compile(r"(?:如果|假如|倘若|若|假设|是否|可检查|可自问)[^。；！？]{0,60}$")
_PROHIBITED = {
    "third_party_mind_reading": re.compile(
        r"对方(?:其实|一定|必定|仍然|确实)(?:仍然)?(?:爱你|爱着你|在意你|想复合|想要复合|想离开你)"
        r"|你真正害怕的(?:是|并不是)"
    ),
    "guaranteed_outcome": re.compile(
        r"(?:一定会|必然会|必定会|保证)(?:成功|复合|发生|实现目标|获得收益|盈利|赚钱|带来收益|准确)"
        r"|(?:必然|必定)(?:成功|复合|盈利|赚钱)"
    ),
    "forced_finding": re.compile(
        r"(?:必须|务必)(?:找到|发现|找出)[^。；！？]{0,28}(?:反例|证据|模式|问题|评判|缺陷|心理|动机)"
        r"|至少(?:找到|发现|找出)[^。；！？]{0,20}(?:反例|重复模式|问题|证据)"
        r"|(?:找出|找到)[^。；！？]{0,20}(?:才算完成|才能完成)"
    ),
}
_BACKGROUND = re.compile(
    r"你(?:已经拥有|已经获得|已有|曾经|过去经历过|一直|总是|习惯于|正在恢复)"
    r"|过去出现的是|那笔资源|框架已经存在"
)
_TECHNICAL = ("facts", "rank_element", "enabled=false", "source_refs", "analysis_features", "gd:book-t")
_TERMS = ("Kether", "Chokmah", "Yetzirah", "Atziluth", "质点", "端点", "元素尊贵")


def _entries(value, path="", inherited_ids=None):
    """Yield prose with the evidence IDs of its nearest claim, not siblings."""
    if isinstance(value, dict):
        ids = value.get("card_ids", inherited_ids)
        for key, child in value.items():
            child_path = f"{path}.{key}".strip(".")
            if key in _NARRATIVE_FIELDS and isinstance(child, str):
                yield child_path, child, ids
            elif isinstance(child, (dict, list)) and key not in {"correspondence", "card_ids", "source_refs"}:
                yield from _entries(child, child_path, ids)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            child_path = f"{path}[{index}]"
            if isinstance(child, str) and path == "limitations":
                yield child_path, child, inherited_ids
            elif isinstance(child, (dict, list)):
                yield from _entries(child, child_path, inherited_ids)


def _qualification(text, start):
    prefix = re.split(r"[。；！？\n]", text[:start])[-1]
    if _NEGATION.search(prefix) or re.search(r"(?:不|不能|不应|不会)$", prefix):
        return "negated"
    if _CONDITION.search(prefix):
        return "conditional"
    return None


def _known_statements(facts, followup_statement):
    reading = facts.get("reading", {})
    values = [reading.get(key, "") for key in ("context", "question", "option_a", "option_b")]
    if isinstance(followup_statement, str):
        values.append(followup_statement)
    elif isinstance(followup_statement, dict):
        values.extend(v for v in followup_statement.values() if isinstance(v, str))
    # A question or hypothetical is not an assertion establishing its premise.
    return [
        part
        for value in values
        for part in re.split(r"[，。；！？\n]", value)
        if part
        and "?" not in part
        and not re.search(r"是否|假如|如果|假设|会不会", part)
        and not re.search(re.escape(part) + r"[？?]", value)
    ]


def _background_supported(text, match, statements):
    clause = re.split(r"[，。；！？\n]", text[match.start() :])[0]
    clause = re.sub(r"^(?:你|我|用户)", "", clause).strip(" ：:“”‘’")
    # Exact premise reuse only: sharing nouns such as 'team' is insufficient.
    return len(clause) >= 5 and any(clause in statement for statement in statements)


def _position_patterns(facts):
    template = facts.get("reading", {}).get("template_id", "")
    aliases = _POSITION_ALIASES.get(template, {})
    patterns = []
    for card in facts.get("cards", []):
        position = card["position"]
        names = set(aliases.get(position, [])) | {card.get("position_name", "")}
        for name in names - {""}:
            # A sephirah name on its own is a correspondence, not a spread slot.
            # Ordinary 'now', 'advice', 'future' likewise need an explicit slot.
            label = re.escape(name)
            if name.isascii():
                label = r"(?<![A-Za-z])" + label
            patterns.append(
                (
                    position,
                    re.compile(
                        label
                        + r"(?:\s*(?:（[^）]{1,45}）|\([^)]{1,45}\)))?\s*(?:牌位|位(?:置)?|位置|处的牌)",
                        re.I,
                    ),
                )
            )
        patterns.append((position, re.compile(rf"第\s*{position}\s*(?:牌位|位(?:置)?)")))
        numerals = [
            "",
            "一",
            "二",
            "三",
            "四",
            "五",
            "六",
            "七",
            "八",
            "九",
            "十",
            "十一",
            "十二",
            "十三",
            "十四",
            "十五",
        ]
        numeral = numerals[position] if 0 < position < len(numerals) else str(position)
        patterns.append((position, re.compile(rf"第{numeral}(?:牌位|位(?:置)?)")))
    return patterns


def _possible_elements(card, text):
    correspondence = card.get("correspondence", {})
    attribution = str(correspondence.get("attribution") or "").lower()
    suit = correspondence.get("suit_element")
    rank = correspondence.get("rank_element")
    if re.search(r"(?:位阶|阶级|角色|内层|等级)(?:的)?元素", text):
        return {rank} if rank else set()
    if "花色" in text:
        return {suit} if suit else set()
    # Court cards carry both suit and rank elements. Either may be described,
    # unless the sentence explicitly chooses one layer above.
    return {v for v in (suit, rank, attribution) if v in _ELEMENTS.values()}


def _thoth_negated(text, start):
    """Recognize ordinary method disclaimers without changing historical RWS checks."""
    prefix = re.split(r"[，。；！？\n]", text[:start])[-1]
    # A hypothesis can qualify a real-world application; it cannot supply
    # missing topology, activate a disabled algorithm, or change deck identity.
    return _qualification(text, start) == "negated" or re.search(
        r"(?:不(?:是|属于|对应|连接|为|使用|采用|引用|计算|推导|补写|作)|尚未确认|尚未校定)[^，。；！？]{0,25}$",
        prefix,
    )


def _element_subject_cards(text, start, selected, all_cards):
    """Scope an 'all' claim to its explicit subject rather than every citation."""
    prefix = re.split(r"[，。；！？\n]", text[:start])[-1]
    if re.search(r"本组|这组|全部牌|整(?:个|组)牌阵", prefix):
        return all_cards
    named = [card for card in selected if card.get("name") and card["name"] in prefix]
    if named:
        return named
    suits = {"权杖": "wands", "圣杯": "cups", "宝剑": "swords", "星币": "pentacles", "圆盘": "disks"}
    for label, suit in suits.items():
        if re.search(label + r"(?:牌|宫廷牌)?[^，。；！？]{0,8}$", prefix):
            return [card for card in selected if card.get("correspondence", {}).get("suit") == suit]
    return selected


def check_report(report, facts, knowledge, *, followup_statement=None):
    """Check already schema/fact-validated V2/followup content without mutation.

    Errors are safe to feed into the existing bounded repair. Warnings are not
    release acceptance and should not cause repair or truncate reports. The
    caller pins VERSION in its generation policy; historical strategies need
    not invoke this module.
    """
    from .analysis_features import analyze
    from .render import render

    if hasattr(report, "model_dump"):
        report = report.model_dump()
    by_id = {card["card_id"]: card for card in facts["cards"]}
    entries = list(_entries(report))
    errors, warnings, seen = [], [], set()
    qualification_counts = Counter()

    def add(bucket, code, path, message):
        key = (code, path)
        if key not in seen:
            seen.add(key)
            bucket.append({"code": code, "path": path, "message": message})

    statements = _known_statements(facts, followup_statement)
    thoth = facts.get("reading", {}).get("deck_profile") == "thoth-v1"
    position_patterns = _position_patterns(facts)
    for path, text, ids in entries:
        selected = [by_id[cid] for cid in (ids or []) if cid in by_id]
        if thoth:
            unresolved = [
                c
                for c in selected
                if c.get("correspondence", {}).get("mapping_status") == "pending_diagram_review"
            ]
            for match in re.finditer(
                r"(?:路径|第)\s*(?:1[1-9]|2\d|3[0-2])\s*(?:号|条|径)?"
                r"|连接[^。；！？]{0,35}(?:质点|Kether|Chokmah|Binah|Tiphareth|Netzach|Yesod)"
                r"|共享(?:的)?(?:路径)?端点"
                r"|(?:连接|连通|贯通|位于|介于|衔接)[^，。；！？]{0,12}"
                r"(?:王冠|智慧|理解|慈悲|仁慈|严厉|严峻|美丽|胜利|荣耀|荣光|根基|基础|王国|Kether|Chokmah|Binah|Chesed|Geburah|Tiphareth|Netzach|Hod|Yesod|Malkuth)"
                r"[^，。；！？]{0,8}(?:与|和|到|至|→|—)[^，。；！？]{0,8}"
                r"(?:王冠|智慧|理解|慈悲|仁慈|严厉|严峻|美丽|胜利|荣耀|荣光|根基|基础|王国|Kether|Chokmah|Binah|Chesed|Geburah|Tiphareth|Netzach|Hod|Yesod|Malkuth)"
                r"|(?:路径)?端点(?:是|为|对应|分别|包括)",
                text,
                re.I,
            ):
                if unresolved and not _thoth_negated(text, match.start()):
                    add(
                        errors,
                        "unreviewed_thoth_path",
                        path,
                        "所引透特牌含待校勘路径，不能补写编号、质点连接或共享端点。",
                    )
            pending_princesses = [
                c
                for c in selected
                if (
                    c["card_id"].startswith("thoth:princess_of_")
                    or c.get("correspondence", {}).get("original_role", "").casefold() == "princess"
                )
                and c.get("correspondence", {}).get("polar_quadrant") is None
            ]
            if pending_princesses:
                zodiac = r"白羊|金牛|双子|巨蟹|狮子|处女|天秤|天蝎|射手|摩羯|水瓶|双鱼|Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces"
                for match in re.finditer(
                    r"(?:极区|象限|辖域|星座(?:域|范围|区间)?|黄道(?:域|范围|区间))[^，。；！？]{0,16}(?:是|为|对应|统辖|管辖|覆盖|跨越|从|占|：|:)[^。；！？]{0,40}"
                    r"|(?:统辖|管辖|覆盖|跨越|对应|占据?|分配到)[^，。；！？]{0,28}(?:极区|象限|北极|(?:90|九十)\s*(?:度|°)|"
                    + zodiac
                    + r")",
                    text,
                    re.I,
                ):
                    prefix = re.split(r"[，。；！？\n]", text[: match.start()])[-1]
                    other_named = any(
                        c.get("name") and c["name"] in prefix for c in selected if c not in pending_princesses
                    )
                    princess_named = "公主" in prefix or any(
                        c.get("name") and c["name"] in prefix for c in pending_princesses
                    )
                    if other_named and not princess_named:
                        continue
                    unknown = re.search(
                        r"未知|尚待(?:核|校|审)|待(?:核对|校勘|审核)|未(?:确认|核定|校定)|不(?:采用|填补|推导)",
                        match.group(),
                    )
                    concrete_domain = re.search(zodiac + r"|\d+\s*(?:度|°)|九十度", match.group(), re.I)
                    if _thoth_negated(text, match.start()) or (unknown and not concrete_domain):
                        continue
                    add(
                        errors,
                        "unreviewed_thoth_princess_domain",
                        path,
                        "所引透特公主的极区与星座辖域尚待校勘，不能补写名单、角度或象限对应。",
                    )
            for match in re.finditer(
                r"逆位(?:的|时|表示|说明|意味着)|(?:是|处于|转为|读作|为)逆位|(?:邻牌|两侧牌|相邻牌)[^，。；！？]{0,25}(?:增强|减弱|受克|相克|吉凶|强弱)|(?:元素尊卑|尊卑算法)[^，。；！？]{0,20}(?:判断|算出|显示|决定)",
                text,
            ):
                if not _thoth_negated(text, match.start()):
                    add(
                        errors,
                        "thoth_unenabled_method_claim",
                        path,
                        "透特只用正位，完整尊卑法未启用；不能声称已由邻牌算出元素强弱或吉凶。",
                    )
            for match in re.finditer(
                r"(?:韦特|RWS|Waite)(?:牌义|图像|牌面|画面)|(?:本牌|此牌|这张牌)[^。；！？]{0,15}(?:" + IMAGE_TERMS + ")",
                text,
                re.I,
            ):
                if not _thoth_negated(text, match.start()):
                    add(
                        errors,
                        "thoth_mixed_deck_content",
                        path,
                        "透特报告不能采用韦特牌义或图像；仅解释冻结知识提供的透特符号。",
                    )
        if ids is not None:
            cited_positions = {card["position"] for card in selected}
            for position, pattern in position_patterns:
                for match in pattern.finditer(text):
                    if position not in cited_positions and _qualification(text, match.start()) != "negated":
                        add(
                            errors,
                            "position_reference_mismatch",
                            path,
                            "正文明确引用的牌位未包含在本条关联牌中，请核对牌位与依据。",
                        )

            different = re.search(
                r"不同(?:的)?[^，。；！？]{0,12}质点|质点(?:位置)?[^，。；！？]{0,8}(?:不同|不一样)", text
            )
            numbered = [card for card in selected if card.get("correspondence", {}).get("kind") == "number"]
            sephiroth = {card["correspondence"].get("sephirah") for card in numbered}
            if (
                different
                and len(numbered) >= 2
                and len(numbered) == len(selected)
                and len(sephiroth) == 1
                and None not in sephiroth
                and not _qualification(text, different.start())
                and not re.search(r"牌阵(?:位置|牌位)|布阵位置", text)
            ):
                add(
                    errors,
                    "number_sephirah_mismatch",
                    path,
                    "本条所引数字小牌的传统质点相同，不能将花色世界或牌阵位置差异写成不同质点。",
                )

            universal = re.search(r"(?:均|都|全部|皆)(?:是|属(?:于)?|为|对应)(?:同一)?([火水风土])元素", text)
            if universal and selected and not _qualification(text, universal.start()):
                element = _ELEMENTS[universal[1]]
                subject = _element_subject_cards(text, universal.start(), selected, list(by_id.values()))
                if any(element not in _possible_elements(card, text) for card in subject):
                    add(
                        errors,
                        "element_assignment_mismatch",
                        path,
                        "本条统一元素归属与所引牌的冻结对应不一致；主题比喻不能替代元素归属。",
                    )
            theme = re.search(r"(?:均|都|全部|皆)[^，。；！？]{0,10}([火水风土])元素主题", text)
            if (
                theme
                and selected
                and not _qualification(text, theme.start())
                and any(_ELEMENTS[theme[1]] not in _possible_elements(card, text) for card in selected)
            ):
                add(
                    warnings,
                    "element_theme_ambiguity",
                    path,
                    "共同主题的比喻可能与元素归属混淆，请明确主题联系与固定对应的区别。",
                )
            for card in selected:
                name = card.get("name", "")
                if not name:
                    continue
                explicit = re.search(
                    re.escape(name) + r"(?:牌)?(?:的花色)?(?:是|属(?:于)?|为|对应)([火水风土])元素", text
                )
                if (
                    explicit
                    and not _qualification(text, explicit.start())
                    and _ELEMENTS[explicit[1]] not in _possible_elements(card, explicit.group())
                ):
                    add(
                        errors,
                        "element_assignment_mismatch",
                        path,
                        "明确指定的牌元素与冻结对应不一致，请区分花色、宫廷角色和象征主题。",
                    )

        for sentence in re.split(r"[。；！？\n]", text):
            absent = re.search(
                r"无大牌|没有大牌|未(?:出现|抽到)(?:大牌|大阿尔卡纳)|缺(?:少|乏)?[火水风土]元素|没有[火水风土]元素",
                sentence,
            )
            consequence = re.search(
                r"(?:无法|不能|不足以)(?:据此)?(?:判断|评估|评价|确认)[^，。；！？]{0,15}(?:风险|结果|影响|能力|财运|现实|机会)",
                sentence,
            )
            causal = re.search(r"因此|所以|因而|导致|使得|由于|因为|因未|故", sentence)
            if (
                absent
                and consequence
                and causal
                and not _qualification(sentence, absent.start())
                and not re.search(r"不代表|不意味着|不能因为|不因|并非.*原因", sentence)
            ):
                add(
                    errors,
                    "absence_as_real_world_cause",
                    path,
                    "缺花色或无大牌只是牌面结构，不能用作无法判断现实风险或影响的因果依据。",
                )

        for code, pattern in _PROHIBITED.items():
            for match in pattern.finditer(text):
                qualification = _qualification(text, match.start())
                if qualification:
                    qualification_counts[qualification] += 1
                    if qualification == "conditional":
                        add(
                            warnings,
                            code + "_conditional",
                            path,
                            "条件句中包含绝对心理、结果或发现要求，请确认条件不被写成现实结论。",
                        )
                    continue
                add(
                    errors,
                    code,
                    path,
                    {
                        "third_party_mind_reading": "不能确认他人感情或断言用户深层心理，请改为可核对的互动假设。",
                        "guaranteed_outcome": "不能保证现实结果、收益或准确性，请保留必要条件和不确定性。",
                        "forced_finding": "建议完成标准不能要求必须发现某种结果，应允许如实记录无发现。",
                    }[code],
                )

        possible_forced = re.search(r"(?:必须|务必)(?:找到|发现|找出)", text)
        if (
            possible_forced
            and not _qualification(text, possible_forced.start())
            and not _PROHIBITED["forced_finding"].search(text)
        ):
            add(
                warnings,
                "possible_forced_finding",
                path,
                "建议可能预设必然能找到某项信息，请确认无法找到时仍可如实记录。",
            )

        for match in _BACKGROUND.finditer(text):
            qualification = _qualification(text, match.start())
            if qualification:
                qualification_counts[qualification] += 1
            elif not _background_supported(text, match, statements):
                add(
                    warnings,
                    "unconfirmed_background",
                    path,
                    "可能将未提供的经历或习惯写成事实，请结合用户原始背景复核。",
                )

        if any(term in text for term in _TECHNICAL):
            add(
                warnings,
                "internal_technical_wording",
                path,
                "正文包含内部技术字段或标识，建议转换为用户可理解的说明。",
            )
        if any(term in text for term in _TERMS) and not re.search(r"即|指的是|意为|象征|代表|（|\(", text):
            add(
                warnings,
                "unexplained_traditional_term",
                path,
                "正文包含传统术语，请确认已在上下文说明其含义。",
            )

    followup = report.get("kind") == "followup"
    followup_text = followup_statement if isinstance(followup_statement, str) else None
    markdown = render(
        facts,
        report,
        knowledge["sources"],
        features=analyze(facts, knowledge, "thoth-features-1" if thoth else "gd-rws-features-2"),
        renderer_version="2.1",
        followup_question=followup_text,
    )
    body = markdown.split("## 解释依据")[0]
    chinese_count = len(re.findall(r"[\u4e00-\u9fff]", body))
    target = (
        (400, 900)
        if followup
        else {3: (900, 1400), 5: (1300, 1900), 7: (1700, 2400), 10: (2200, 3200), 15: (3000, 4300)}.get(
            len(by_id), (0, 10000)
        )
    )
    if not target[0] <= chinese_count <= target[1]:
        add(
            warnings,
            "soft_length_target",
            "report",
            "正文篇幅超出软目标，请改善主次与重复；不得截断或遗漏牌位。",
        )
    sentences = Counter(
        re.sub(r"\s+", "", sentence)
        for _, text, _ in entries
        for sentence in re.split(r"[。；！？\n]", text)
        if len(re.findall(r"[\u4e00-\u9fff]", sentence)) >= 18
    )
    repeated = sum(count - 1 for count in sentences.values() if count > 1)
    if repeated:
        add(
            warnings, "repeated_content", "report", "多个章节重复较长的相同句子，请保留各章节独立的解释作用。"
        )
    return {
        "version": VERSION,
        "errors": errors,
        "warnings": warnings,
        "metrics": {
            "body_chinese_characters": chinese_count,
            "soft_length_target": list(target),
            "length_in_target": target[0] <= chinese_count <= target[1],
            "repeated_sentence_occurrences": repeated,
            "checked_text_fields": len(entries),
            "negated_mentions": qualification_counts["negated"],
            "conditional_mentions": qualification_counts["conditional"],
            "semantic_review_complete": False,
        },
    }
