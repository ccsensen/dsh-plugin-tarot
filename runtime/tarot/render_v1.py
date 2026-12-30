def render(facts, report, sources):
    """Render facts from persisted records, never from generated card headings."""
    parts = [
        f"# {facts['spread']['name']}解读",
        f"记录编号：{facts['cast_id']}",
        f"问题：{facts['reading']['question']}",
        "## 概括",
        report["summary"],
        "## 逐牌解读",
    ]
    for card, item in zip(facts["cards"], report["per_card"]):
        direction = "正位" if card["orientation"] == "upright" else "逆位"
        parts.extend(
            [
                f"### {card['position']}. {card['position_name']}：{card['name']}（{direction}）",
                item["text"],
                "依据：" + "、".join(item["source_refs"]),
            ]
        )
    for key, title in [
        ("combinations", "组合关系"),
        ("tree_relations", "卡巴拉关系"),
        ("conclusions", "综合结论"),
        ("actions", "行动建议"),
    ]:
        parts.append("## " + title)
        for item in report[key]:
            parts.append(f"- {item['text']}（依据：{'、'.join(item['source_refs'])}）")
    parts.extend(["## 条件与其他解释", *["- " + s for s in report["limitations"]], "## 来源"])
    used = {
        ref
        for key in ("per_card", "combinations", "tree_relations", "conclusions", "actions")
        for item in report[key]
        for ref in item["source_refs"]
    }
    for source in sources:
        if source["id"] in used:
            parts.append(
                f"- {source['id']}：{source['title']}；{source['locator']}"
                + (f" [查看来源]({source['url']})" if source.get("url") else "")
            )
    parts.append("\n同阵追问请使用以上记录编号。")
    return "\n\n".join(parts)
