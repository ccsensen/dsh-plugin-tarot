"""Versioned deterministic presentation. Model text cannot supply headings or URLs."""

from .assets import load_json

import hashlib
import html
import re

from .errors import DomainError
from .render_v1 import render as render_v1
from .store import digest


_HANDBOOK = load_json("rules/handbook.json")


def text(value):
    value = html.escape(str(value), quote=False)
    return re.sub(r"([\\`*{}_\[\]<>#|!])", r"\\\1", value).replace("\n", " ")


def claims(report):
    result = [report["direct_answer"], *report["per_card"], *report["actions"], *report["conditions"]]
    if report["kind"] == "initial":
        result += [
            report["overview"],
            report["closing"],
            *report["synthesis"],
            *report["kabbalah"]["claims"],
            *report["blind_spots"],
        ]
    else:
        result.append(report["relation_to_previous"])
    return result


def render(
    facts, report, sources, *, features=None, followup_question=None, reference_id=None, renderer_version=None
):
    version = report.get("report_version", "1.0")
    renderer_version = renderer_version or version
    if renderer_version not in {"1.0": {"1.0"}, "2.0": {"2.0", "2.1", "2.2"}}.get(version, set()):
        raise DomainError("REPORT_VERSION_UNSUPPORTED", "渲染策略与报告版本不兼容", 409)
    if version == "1.0":
        return render_v1(facts, report, sources)
    if version != "2.0":
        raise DomainError("REPORT_VERSION_UNSUPPORTED", "报告版本不可用", 409)
    sources = {s["id"]: s for s in sources}
    used = list(dict.fromkeys(ref for c in claims(report) for ref in c["source_refs"]))
    numbers = {ref: i + 1 for i, ref in enumerate(used)}

    def cited(item, field="text"):
        return text(item[field]) + " " + "".join(f"[{numbers[r]}]" for r in item["source_refs"])

    followup = report["kind"] == "followup"
    thoth = facts.get("reading", {}).get("deck_profile") == "thoth-v1"
    parts = [
        f"# {text(facts['spread']['name'])}{'原阵追问' if followup else '解读'}",
        f"记录编号：{facts['cast_id']}",
        f"原问题：{text(facts['reading']['question'])}",
    ]
    if thoth:
        parts += [
            _HANDBOOK["orientation"]
            if renderer_version == "2.2"
            else _HANDBOOK["orientation_legacy"]
        ]
        if renderer_version == "2.2":
            parts += [_HANDBOOK["overlay"]]
            if facts["spread"].get("definition_origin") != "user_pdf":
                parts += [_HANDBOOK["layout"]]
            if facts["reading"]["template_id"] == "thoth_fifteen_15":
                parts += [
                    _HANDBOOK["selected"]
                    if facts["versions"].get("significator_mode") == "explicit_selection"
                    else _HANDBOOK["random"]
                ]
    if followup:
        parts += [
            f"本次追问：{text(followup_question or '')}",
            f"参考报告：{text(reference_id or '无既往成功报告')}（沿用原牌阵）",
        ]
    else:
        orientation = "仅正位" if facts["reading"]["orientation_policy"] == "upright_only" else "正逆位混合"
        parts += [f"牌数：{len(facts['cards'])}｜策略：{orientation}"]
        if facts["reading"].get("option_a"):
            parts += [
                f"选项A：{text(facts['reading']['option_a'])}",
                f"选项B：{text(facts['reading']['option_b'])}",
            ]
    parts += ["## 直接回答", cited(report["direct_answer"])]
    if not followup:
        parts += ["## 牌阵概览"]
        if renderer_version == "2.0":
            parts += ["| 牌位 | 牌名 | 正逆位 |\n|---|---|---|"]
            rows = [
                f"| {c['position']}. {text(c['position_name'])} | {text(c['name'])} | "
                f"{'正位' if c['orientation'] == 'upright' else '逆位'} |"
                for c in facts["cards"]
            ]
            parts[-1] += "\n" + "\n".join(rows)
        if features:
            counts = f"本组大牌 {features['major_count']} 张、小牌 {features['minor_count']} 张；"
            parts += [
                counts
                + (
                    ("不使用逆位牌义。" if renderer_version == "2.2" else "全部按正位解读。")
                    if thoth
                    else f"正位 {features['orientation_counts']['upright']} 张、逆位 {features['orientation_counts']['reversed']} 张。"
                )
            ]
            if thoth:
                geometry = features.get("spread_geometry", {})
                for group in geometry.get("groups", []):
                    positions = group.get("read_order") or group.get("positions", [])
                    if positions:
                        parts += [
                            f"{text(group.get('name', '牌组'))}："
                            + " → ".join(str(p) for p in positions)
                            + " 号牌位。"
                        ]
                if features.get("pending_paths"):
                    names = [
                        c["name"]
                        for c in facts["cards"]
                        if c["card_id"] in {p["card_id"] for p in features["pending_paths"]}
                    ]
                    parts += [
                        "、".join(text(name) for name in names)
                        + "的路径编号与连接尚待核对，本次不作路径连接解释。"
                    ]
        parts += [cited(report["overview"])]
    parts += ["## 相关牌位" if followup else "## 牌位解读"]
    if renderer_version == "2.2" and features:
        scope = features.get("element_relation_scope", {})
        parts += ["### 元素关系说明（有限规则）", text(scope.get("reason", ""))]
        labels = _HANDBOOK["element_labels"]
        for relation in features.get("pdf_element_relations", []):
            positions = "与".join(str(p) for p in relation["positions"])
            parts += [f"- {positions}号牌位：{labels[relation['relation']]}。"]
        if scope.get("enabled"):
            parts += [_HANDBOOK["element_note"]]
    by_id = {c["card_id"]: c for c in facts["cards"]}
    for item in report["per_card"]:
        c = by_id[item["card_id"]]
        direction = (
            "不使用逆位"
            if thoth and renderer_version == "2.2"
            else "正位"
            if c["orientation"] == "upright"
            else "逆位"
        )
        parts += [
            f"### {c['position']}. {text(c['position_name'])}：{text(c['name'])}（{direction}）",
            " ".join(text(item[k]) for k in ("meaning", "position_effect", "application")),
            "可观察之处：" + cited(item, "observation"),
        ]
    if followup:
        parts += ["## 与原报告的关系", cited(report["relation_to_previous"])]
    else:
        parts += [
            "## 组合关系",
            *["- " + cited(c) for c in report["synthesis"]],
            "## 卡巴拉洞察",
            text(report["kabbalah"]["explanation"]),
            *["- " + cited(c) for c in report["kabbalah"]["claims"]],
        ]
    parts += ["## 条件与其他解释" if followup else "## 可能的盲点与转折条件"]
    parts += ["- " + cited(c) for c in report.get("blind_spots", []) + report["conditions"]]
    parts += ["- " + text(s) for s in report["limitations"]]
    parts += ["## 补充建议" if followup else "## 行动建议"]
    for i, c in enumerate(report["actions"], 1):
        parts += [
            f"{i}. {cited(c)}\n   原因：{text(c['rationale'])}\n   完成标准：{text(c['completion_check'])}"
        ]
    if not followup:
        parts += ["## 核心提醒", cited(report["closing"])]
    parts += [f"同阵追问请沿用记录编号 `{facts['cast_id']}`。", "## 解释依据"]
    for ref in used:
        source = sources[ref]
        category = (
            "编译参考"
            if ref.startswith("thoth:handbook:")
            or source.get("nature") in {"secondary compilation", "user-supplied secondary compilation"}
            else "现代辅助"
            if ref.startswith("modern:")
            else "项目规则"
            if ref.startswith("project:")
            else "传统资料"
        )
        url = source.get("url", "")
        link = (
            f" [查看来源](<{url}>)"
            if url.startswith(("https://", "http://")) and not any(c in url for c in "<>\n\r")
            else ""
        )
        parts += [f"[{numbers[ref]}] {category} · {text(source['title'])}；{text(source['locator'])}{link}"]
    return "\n\n".join(parts)


def snapshot_metadata(facts, report, markdown, renderer_version="2.0"):
    if renderer_version not in ("2.0", "2.1", "2.2"):
        raise DomainError("REPORT_VERSION_UNSUPPORTED", "渲染版本不可用", 409)
    return {
        "report_version": "2.0",
        "renderer_version": renderer_version,
        "report_sha256": digest(report),
        "facts_sha256": digest(facts),
        "markdown_snapshot": markdown,
        "markdown_sha256": hashlib.sha256(markdown.encode()).hexdigest(),
    }


def read_snapshot(facts, report, metadata):
    m = metadata or {}
    body = m.get("markdown_snapshot")
    if (
        m.get("report_version") != "2.0"
        or m.get("renderer_version") not in ("2.0", "2.1", "2.2")
        or (
            m.get("generation_policy")
            and m["generation_policy"].get("renderer_version") != m.get("renderer_version")
        )
        or not isinstance(body, str)
        or not body
        or m.get("report_sha256") != digest(report)
        or m.get("facts_sha256") != digest(facts)
        or m.get("markdown_sha256") != hashlib.sha256(body.encode()).hexdigest()
    ):
        raise DomainError("REPORT_SNAPSHOT_CORRUPTED", "报告正文快照缺失或摘要不一致，不能自动重写", 409)
    return body
