import re

NO_RESULT = "本轮未取得有效的塔罗解读，请稍后重试。"

_STATED = re.compile(r"[（(：:·、—-]?(?:为|是|呈)?(正位|逆位)")
_SOURCE = re.compile(r"(?:韦特)?(?:原典|原文)(?:中的?|的|在)?(正位|逆位)")
_COMPARISON = re.compile(r"(?:而|但|若为|如果是)?(正位|逆位)(?=通常|一般|则|象征|意味着|代表|表示|是|讲)")


def _direction_conflicts(text, labels, named):
    """Locate whole sentences, keeping source attribution inside one paragraph."""
    owner = None
    paragraph_names = set()
    end = 0
    for sentence in re.finditer(r"[^。！？\r\n]+[。！？]?", text):
        if "\n" in text[end:sentence.start()] or "\r" in text[end:sentence.start()]:
            owner = None
            paragraph_names.clear()
        end = sentence.end()
        plain = re.sub(r"[\s*]", "", sentence[0])
        names = set()
        conflict = False
        for clause in re.split(r"[；，,;]", plain):
            for card in named.finditer(clause):
                owner = card[0]
                names.add(owner)
                stated = _STATED.match(clause, card.end())
                if stated and stated[1] != labels[owner]:
                    conflict = True
            source = _SOURCE.match(clause)
            if not source and not named.search(clause) and "正位" in plain and "逆位" in plain:
                source = _COMPARISON.match(clause)
            if source and owner and source[1] != labels[owner]:
                if not names:
                    names.update(paragraph_names)
                conflict = True
        paragraph_names.update(names)
        if conflict:
            yield sentence, next(iter(names)) if len(names) == 1 else None


def _matching_card(rows, card):
    """Reject duplicate positions or IDs even when one row looks correct."""
    if not isinstance(rows, list):
        return None
    matches = [row for row in rows if isinstance(row, dict) and
               (row.get("position") == card["position"] or row.get("card_id") == card["card_id"])]
    if len(matches) != 1 or type(matches[0].get("position")) is not int:
        return None
    row = matches[0]
    if all(row.get(key) == card[key] for key in ("position", "card_id", "orientation")):
        return row
    return None


def _direction_evidence(result, name, label, named):
    """Only quote the current report's uniquely bound, single-card interpretation."""
    cards = result["facts"]["cards"]
    matches = [c for c in cards if c.get("name") == name]
    if len(matches) != 1:
        return None
    card = matches[0]
    if (type(card.get("position")) is not int or card["position"] < 1
            or not isinstance(card.get("card_id"), str) or not card["card_id"].strip()
            or not _matching_card(cards, card)):
        return None
    analysis = result.get("metadata", {}).get("orientation_analysis")
    binding = _matching_card(analysis.get("cards"), card) if isinstance(analysis, dict) else None
    row = _matching_card(result["report"].get("per_card"), card)
    if not binding or not row or row.get("card_ids", [card["card_id"]]) != [card["card_id"]]:
        return None
    if any(item.get("name", name) != name or
           item.get("position_name", card.get("position_name")) != card.get("position_name")
           for item in (row, binding)):
        return None
    evidence = next((s.strip() for s in (row.get("text"), row.get("meaning"))
                     if isinstance(s, str) and s.strip()), "")
    plain = re.sub(r"[\s*]", "", evidence)
    if (not plain or plain.rstrip("。") == name + label or set(named.findall(plain)) - {name}
            or ("正位" if label == "逆位" else "逆位") in plain):
        return None
    # Select the report's own wording. Never flip a label on a different meaning.
    keywords = binding.get("keywords")
    terms = [w for w in keywords if isinstance(w, str) and w and w in evidence] if isinstance(keywords, list) else []
    for part in re.split(r"[。；]", evidence):
        if any(w in part for w in terms):
            evidence = part.strip()
            break
    if name not in evidence:
        evidence = name + label + "，" + evidence
    if not evidence.endswith(("。", "！", "？")):
        evidence += "。"
    return evidence, terms


def _verified_direction(text, result, *, repair=False):
    """Only a bound, successful delivery may repair a comparison. Always recheck the full reply."""
    cards = result.get("facts", {}).get("cards", [])
    labels = {c["name"]: "逆位" if c["orientation"] == "reversed" else "正位"
              for c in cards if c.get("name") and c.get("orientation") in ("upright", "reversed")}
    if not labels:
        return text
    named = re.compile("|".join(re.escape(name) for name in sorted(labels, key=len, reverse=True)))
    pieces = []
    end = 0
    for sentence, name in _direction_conflicts(text, labels, named):
        if not repair or not name:
            return NO_RESULT
        label = labels[name]
        # A bare contradictory draw or an ambiguous comparison is not safe to rewrite.
        if label not in sentence[0] or "|" in sentence[0]:
            return NO_RESULT
        verified = _direction_evidence(result, name, label, named)
        if not verified:
            return NO_RESULT
        evidence, terms = verified
        pieces.append(text[end:sentence.start()])
        paragraph = "".join(pieces).rsplit("\n", 1)[-1]
        # Omit a redundant comparison if this paragraph already explains the same evidence.
        covered = (terms and name + label in paragraph and set(named.findall(paragraph)) == {name}
                   and all(w in paragraph for w in terms))
        if evidence not in paragraph and not covered:
            # Merge repeated headings with their report text.
            prefix, heading, _ = evidence.partition(name + label)
            if heading:
                pieces[-1] = pieces[-1].removesuffix(prefix + heading + "。")
            pieces.append(evidence)
        end = sentence.end()
    if not pieces:
        return text
    corrected = "".join(pieces) + text[end:]
    return _verified_direction(corrected, result)
