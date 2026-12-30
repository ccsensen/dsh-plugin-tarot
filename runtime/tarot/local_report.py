"""Offline evidence summary. The host interprets it in the context of the user's words."""
from .assets import reading_copy

_COPY = reading_copy("report")


class LocalReport:
    async def generate(self, context, repair=None):
        facts = context["facts"]
        rows = context["orientation_analysis"]["cards"]
        links = context["card_combinations"]["links"]
        notes = {c["card_id"]: c for c in context["knowledge"]["cards"]}

        def claim(ids, text):
            refs = ["waite:" + cid for cid in ids]
            if any(s["id"] == "modern:tarot-mcp" for s in context["knowledge"]["sources"]):
                refs.append("modern:tarot-mcp")
            return dict(text=text, card_ids=ids, source_refs=refs)

        cards = []
        for card, info in zip(facts["cards"], rows, strict=True):
            key = card["card_id"]
            if (key, card["position"], card["orientation"]) != (
                    info["card_id"], info["position"], info["orientation"]):
                raise ValueError("方向分析未绑定到实际抽牌")
            orientation = "正位" if card["orientation"] == "upright" else "逆位"
            keywords = "、".join(notes[key]["modern_keywords"][:3])
            text = _COPY["entry"].format(card['position_name'], card['name'], orientation, keywords, info['direction'])
            row = {k:card[k] for k in ("position","card_id","orientation","correspondence")}
            cards.append({**row, **claim([key], text)})

        combinations = []
        for link in links:
            a, b = link["positions"]
            combinations.append(claim(link["card_ids"],
                _COPY["entry_2"].format(a, b, link['focus'], link['interaction'])))
        tree = []
        for card in facts["cards"]:
            info = card["correspondence"]
            if info.get("path_number"):
                line = _COPY["entry_3"].format(info['path_number'])
            elif info.get("sephirah"):
                line = _COPY["entry_4"].format(info['sephirah'])
            else:
                continue
            tree.append(claim([card["card_id"]], card["name"] + line + _COPY["entry_5"]))
        if not tree:
            tree.append(claim([facts["cards"][0]["card_id"]], _COPY["entry_6"]))
        scene = context["knowledge"]["scene_rule"]
        focus = links[0]
        last = links[-1]
        report = dict(summary=_COPY["entry_7"].format(facts['spread']['name'], focus['focus'], last['focus']),
                      per_card=cards, combinations=combinations, tree_relations=tree,
                      conclusions=[claim(focus["card_ids"], focus["interaction"])],
                      actions=[claim(last["card_ids"], scene + last["interaction"])],
                      limitations=[_COPY["entry_8"]])
        return report, {"mode":"local_rules", "model_called":False}

    async def close(self):
        pass
