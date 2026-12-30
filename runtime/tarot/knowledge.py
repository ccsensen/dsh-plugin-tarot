from .assets import load_json, resource
import json
import re
import secrets
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

from .errors import DomainError
from .store import digest


_PROFILES = load_json("rules/profiles.json")


def reading_knowledge(knowledge):
    """Limit the model's Waite source text without changing the frozen knowledge pack."""
    notes = []
    for card in knowledge["cards"]:
        direction = card["orientation"]
        meanings = card["primary_meanings"]
        # Keep bibliographic fields and the shared image description.
        selected = {k: v for k, v in meanings.items()
                    if k not in ("upright", "reversed") or k == direction}
        notes.append({**card, "primary_meanings": selected})
    return {**knowledge, "cards": notes}


class Knowledge:
    @property
    def deck_profile(self):
        return self.pack.get("deck_profile", "rws-gd-v1")

    def with_quality_method(self):
        if self.deck_profile == "thoth-v1":
            return self
        from .quality_method import upgrade_pack

        obj = self.__class__.__new__(self.__class__)
        obj.home = getattr(self, "home", None)
        obj.pack = upgrade_pack(self.pack)
        obj.version = digest(obj.pack)
        obj.cards = {c["id"]: c for c in obj.pack["cards"]}
        obj.sources = {s["id"]: s for s in obj.pack["sources"]}
        return obj

    def __init__(self, home: Path | None = None, *, deck_profile="rws-gd-v1"):
        if deck_profile != "rws-gd-v1":
            raise DomainError("DECK_PROFILE_UNSUPPORTED", "未知塔罗体系", 422)
        file = resource("knowledge/knowledge.json") if home is None else home / "knowledge.json"
        self.home = file.parent
        self.pack = json.loads(file.read_text(encoding="utf-8"))
        if self.deck_profile != deck_profile:
            raise ValueError("Knowledge profile does not match its selected file")
        self.version = digest(self.pack)
        self.cards = {c["id"]: c for c in self.pack["cards"]}
        self.sources = {s["id"]: s for s in self.pack["sources"]}
        if len(self.cards) != 78 or sum(c["arcana"] == "major" for c in self.cards.values()) != 22:
            raise ValueError("Knowledge must contain 78 unique cards and 22 major arcana")
        majors = [c for c in self.cards.values() if c["arcana"] == "major"]
        if deck_profile == "rws-gd-v1":
            if {c["correspondence"]["path_number"] for c in majors} != set(range(11, 33)):
                raise ValueError("Missing or duplicate major paths")
        else:
            confirmed = [c for c in majors if c["correspondence"].get("path_number") is not None]
            paths = {c["correspondence"]["path_number"] for c in confirmed}
            if len(confirmed) != 20 or paths != set(range(11, 33)) - {15, 28}:
                raise ValueError("Thoth confirmed and pending path sets must remain separate")
            if any(not cid.startswith("thoth:") for cid in self.cards):
                raise ValueError("Thoth card identities require their own namespace")
            for cid in ("thoth:emperor", "thoth:star"):
                c = self.cards[cid]["correspondence"]
                if (
                    c["path_number"] is not None
                    or c["endpoints"]
                    or c.get("mapping_status") != "pending_diagram_review"
                ):
                    raise ValueError("Unreviewed Thoth paths must not contain inferred topology")
            if sum(c["correspondence"]["kind"] == "court" for c in self.cards.values()) != 16:
                raise ValueError("Thoth knowledge must contain 16 court cards")
            if self.pack.get("orientation_policy") != "upright_only":
                raise ValueError("Thoth symbolic method requires upright-only orientation")
        for c in majors:
            if any(s not in range(1, 11) for s in c["correspondence"]["endpoints"]):
                raise ValueError("Invalid path endpoint")
        for c in self.cards.values():
            if not c["source_refs"] or not set(c["source_refs"]) <= self.sources.keys():
                raise ValueError("Missing source reference")
            if deck_profile == "thoth-v1" and c.get("primary_source_ref") not in c["source_refs"]:
                raise ValueError("Thoth card must have a specific primary interpretation source")

    def freeze(self, data_home: Path):
        directory = data_home / "knowledge"
        directory.mkdir(exist_ok=True, parents=True)
        path = directory / f"{self.version}.json"
        if path.exists():
            if digest(json.loads(path.read_text())) != self.version:
                raise DomainError("KNOWLEDGE_CORRUPTED", "知识包摘要不一致", 500)
        else:
            path.write_text(json.dumps(self.pack, ensure_ascii=False, indent=2))
        return self.version

    @classmethod
    def frozen(cls, data_home: Path, version: str):
        if len(version) != 64 or any(c not in "0123456789abcdef" for c in version):
            raise DomainError("KNOWLEDGE_CORRUPTED", "非法知识版本", 500)
        path = data_home / "knowledge" / f"{version}.json"
        if not path.exists():
            raise DomainError("KNOWLEDGE_MISSING", "原知识版本缺失，不能用新版代替", 409)
        obj = cls.__new__(cls)
        obj.pack = json.loads(path.read_text())
        if digest(obj.pack) != version:
            raise DomainError("KNOWLEDGE_CORRUPTED", "原知识版本摘要不一致", 500)
        obj.version = version
        obj.cards = {c["id"]: c for c in obj.pack["cards"]}
        obj.sources = {s["id"]: s for s in obj.pack["sources"]}
        return obj

    def draw(self, cast_id, reading, rng=None):
        self.validate_significator(reading)
        if reading.get("deck_profile", "rws-gd-v1") != self.deck_profile:
            raise DomainError("DECK_PROFILE_MISMATCH", "起牌体系与知识版本不一致", 409)
        if self.deck_profile == "thoth-v1" and reading.get("orientation_policy") != "upright_only":
            raise DomainError("ORIENTATION_UNSUPPORTED", "透特当前方法不使用独立逆位牌义", 422)
        rng = rng or secrets.SystemRandom()
        ids = sorted(self.cards)
        rng.shuffle(ids)
        significator = reading.get("significator_card_id")
        if significator:
            if (
                self.deck_profile != "thoth-v1"
                or reading["template_id"] != "thoth_fifteen_15"
                or significator not in self.cards
            ):
                raise DomainError("SIGNIFICATOR_UNSUPPORTED", "请选择本透特牌组中的代表牌", 422)
            ids.remove(significator)
            ids.insert(0, significator)
        spread = self.pack["spreads"].get(reading["template_id"])
        if spread is None:
            raise DomainError("SPREAD_UNSUPPORTED", "该体系不支持指定牌阵", 422)
        cards = []
        for position, card_id in zip(spread["positions"], ids):
            orientation = (
                "reversed"
                if reading["orientation_policy"] == "mixed_50_50" and rng.randrange(2)
                else "upright"
            )
            card = self.cards[card_id]
            cards.append(
                {
                    "card_id": card_id,
                    "name": card["name_zh"],
                    "name_en": card["name"],
                    "position": position["index"],
                    "position_name": position["name"],
                    "orientation": orientation,
                    "correspondence": card["correspondence"],
                }
            )
        versions = {
            "schema": "1.0",
            "deck": "rws-identity-1",
            "correspondences": "gd-rws-1",
            "knowledge": self.version,
            "spread": spread["version"],
        }
        if self.deck_profile == "thoth-v1":
            versions.update(
                deck_profile=self.deck_profile,
                deck=self.pack["deck_version"],
                correspondences=self.pack["correspondences_version"],
                method_profile=self.pack["method_profile"],
            )
        # New display metadata never rewrites frozen facts from older casts.
        if self.pack.get("element_rules", {}).get("rule_catalog_version"):
            versions["rule_catalog"] = self.pack["element_rules"]["rule_catalog_version"]
            for drawn in cards:
                drawn["display"] = self.display_for(drawn["card_id"])
            if reading["template_id"] == "thoth_fifteen_15":
                versions["significator_mode"] = (
                    "explicit_selection" if significator else "project_random_variant"
                )
        return {
            "cast_id": cast_id,
            "created_at": datetime.now(UTC).isoformat(),
            "reading": reading,
            "spread": spread,
            "cards": cards,
            "versions": versions,
            "audit_shuffle": ids,
            "random_method": "system-random-fisher-yates-preselected-v1"
            if significator
            else "system-random-fisher-yates-v1",
        }

    def validate_cast(self, cast_id, reading, facts):
        """Validate the completed draw against the original input and its frozen pack."""
        def require(condition, message):
            if not condition:
                raise DomainError("INVALID_SPREAD", message, 409)

        require(isinstance(facts, dict) and facts.get("cast_id") == cast_id
                and isinstance(facts.get("created_at"), str), "牌阵编号或起牌时间无效")
        require(isinstance(reading, dict) and facts.get("reading") == reading
                and reading.get("deck_profile", "rws-gd-v1") == self.deck_profile,
                "牌阵与原始起牌请求不一致")
        template = reading.get("template_id")
        spread = self.pack["spreads"].get(template) if isinstance(template, str) else None
        require(spread and digest(facts.get("spread")) == digest(spread), "牌阵模板或牌位不符")
        versions = facts.get("versions")
        require(isinstance(versions, dict) and versions.get("knowledge") == self.version
                and versions.get("deck_profile", "rws-gd-v1") == self.deck_profile
                and versions.get("deck") == self.pack.get("deck_version", "rws-identity-1")
                and versions.get("spread") == spread["version"]
                and versions.get("correspondences") == self.pack.get("correspondences_version", "gd-rws-1"),
                "牌组或牌阵版本不符")
        policy = reading.get("orientation_policy")
        require(policy in ("mixed_50_50", "upright_only")
                and (self.deck_profile != "thoth-v1" or policy == "upright_only"),
                "牌组正逆位策略不符")
        cards = facts.get("cards")
        positions = spread["positions"]
        require(isinstance(cards, list) and len(cards) == len(positions) == spread["card_count"],
                "牌张数量不符")
        seen = set()
        for pos, card in zip(positions, cards):
            require(isinstance(card, dict) and type(card.get("position")) is int
                    and card["position"] == pos["index"] and card.get("position_name") == pos["name"],
                    "牌位序号或名称不符")
            cid = card.get("card_id")
            require(isinstance(cid, str) and cid in self.cards, "牌面不属于原牌组")
            require(cid not in seen, "牌阵出现重复牌面")
            seen.add(cid)
            identity = self.cards[cid]
            require(card.get("name") == identity["name_zh"] and card.get("name_en") == identity["name"]
                    and card.get("correspondence") == identity["correspondence"], "牌面信息与牌组不符")
            require(card.get("orientation") == "upright"
                    or (policy == "mixed_50_50" and card.get("orientation") == "reversed"),
                    "牌面方向与正逆位策略不符")
        significator = reading.get("significator_card_id")
        require(not significator or cards[0]["card_id"] == significator, "代表牌与预选不符")
        shuffle = facts.get("audit_shuffle")
        if shuffle is not None:
            require(isinstance(shuffle, list) and shuffle[:len(cards)] == [c["card_id"] for c in cards],
                    "牌面与原始抽牌顺序不符")

    def validate_significator(self, reading):
        selected = reading.get("significator_card_id")
        if selected and (
            self.deck_profile != "thoth-v1"
            or reading["template_id"] != "thoth_fifteen_15"
            or selected not in self.cards
            or self.cards[selected]["correspondence"]["kind"] not in {"path", "court"}
        ):
            raise DomainError("SIGNIFICATOR_UNSUPPORTED", "代表牌须为本透特牌组的大牌或宫廷牌", 422)

    def display_for(self, card_id):
        if not self.pack.get("element_rules", {}).get("rule_catalog_version"):
            return None
        return {
            "asset_card_id": self.cards[card_id]
            .get("cross_tradition_mapping", {})
            .get("rws_card_id", card_id),
            "deck_system": "thoth" if self.deck_profile == "thoth-v1" else "riderWaite",
        }

    def retrieve(self, facts):
        notes, refs = [], {"project:spreads-v1", "project:scenes-v1"}
        is_thoth = self.deck_profile == "thoth-v1"
        if is_thoth:
            refs = set(self.pack.get("method_source_refs", []))
            refs.update(self.pack.get("spread_source_refs", []))
            refs.add(facts["spread"]["source_ref"])
            if "project:scenes-v1" in self.sources:
                refs.add("project:scenes-v1")
        elif "quality_method" in self.pack:
            from .quality_method import METHOD_ID

            refs.add(METHOD_ID)
            refs.add("modern:tarot-mcp")  # Keep baseline prompt support on the same comparison knowledge.
        for drawn in facts["cards"]:
            card = self.cards[drawn["card_id"]]
            refs.update(card["source_refs"])
            notes.append(
                {
                    "card_id": card["id"],
                    "name": card["name"],
                    "orientation": drawn["orientation"],
                    "primary_meanings": card["primary_meanings"],
                    "modern_keywords": card["keywords"].get(drawn["orientation"], []),
                    "correspondence": card["correspondence"],
                    "source_refs": card["source_refs"],
                }
            )
            if is_thoth:
                notes[-1].update(
                    primary_source_ref=card["primary_source_ref"],
                    **{
                        k: card[k]
                        for k in (
                            "image_basis",
                            "core_meaning",
                            "constructive_expression",
                            "strained_expression",
                            "scene_applications",
                            "thoth_title",
                            "thoth_title_zh",
                            "symbolic_details",
                            "cross_tradition_mapping",
                        )
                        if k in card
                    },
                )
        scene = facts["reading"]["scene"]
        result = {
            "cards": notes,
            "scene_rule": self.pack["scenes"][scene],
            "scene": scene,
            "sephiroth": self.pack["sephiroth"],
            "element_rules": self.pack["element_rules"],
            "sources": [self.sources[r] for r in sorted(refs)],
            "rules": list(_PROFILES["rws-gd-v1"]),
            "review_status": self.pack["review_status"],
        }
        if "quality_method" in self.pack:
            result["quality_method"] = self.pack["quality_method"]
        if is_thoth:
            result.update(
                deck_profile=self.deck_profile,
                method_profile=self.pack["method_profile"],
                orientation_policy="upright_only",
                rules=list(_PROFILES["thoth-v1"]),
            )
        return result

    def lookup(self, *, card_id=None, query="", limit=5):
        """Read-only knowledge retrieval. Never draws cards or calls a model."""
        if card_id:
            if card_id not in self.cards:
                raise DomainError("CARD_NOT_FOUND", "该体系中没有此牌ID", 404)
            selected = [self.cards[card_id]]
        else:

            def normalize(value):
                return " ".join(unicodedata.normalize("NFKC", value).casefold().split())

            def strings(value):
                if isinstance(value, str):
                    yield normalize(value)
                elif isinstance(value, dict):
                    for child in value.values():
                        yield from strings(child)
                elif isinstance(value, list):
                    for child in value:
                        yield from strings(child)

            needle = normalize(query)
            named, general = [], []
            tokens = [
                word
                for word in re.findall(r"[\w:]+", needle)
                if word not in {"of", "the", "and", "or", "please", "show", "me", "about"}
            ]
            for order, card in enumerate(self.cards.values()):
                if not needle:
                    general.append((0, order, card))
                    continue
                labels = list(
                    dict.fromkeys(
                        label
                        for key in (
                            "id",
                            "name",
                            "name_zh",
                            "aliases",
                            "title",
                            "thoth_title",
                            "thoth_title_zh",
                        )
                        for label in strings(card.get(key))
                        if label
                    )
                )
                hits = []
                for label in labels:
                    pattern = re.escape(label)
                    if re.search(r"[a-z0-9]", label):
                        pattern = r"(?<![a-z0-9_])" + pattern + r"(?![a-z0-9_])"
                    match = re.search(pattern, needle)
                    if match:
                        hits.append(match.start())
                if hits:
                    named.append((min(hits), order, card))
                # Only approved searchable values are indexed; quarantined
                # correspondence candidates never participate in matching.
                index = " ".join(
                    value
                    for key in (
                        "id",
                        "name",
                        "name_zh",
                        "keywords",
                        "core_meaning",
                        "title",
                        "aliases",
                        "thoth_title",
                        "thoth_title_zh",
                    )
                    for value in strings(card.get(key))
                )
                if needle in index:
                    general.append((0, order, card))
                elif len(tokens) > 1 and all(token in index for token in tokens):
                    general.append((1, order, card))
            # Explicit card identities take precedence over topic words.
            # Multiple named cards follow their first mention in the query.
            selected = [card for _, _, card in sorted(named or general, key=lambda row: row[:2])[:limit]]
        refs = set(self.pack.get("method_source_refs", []))
        cards = []
        for card in selected:
            refs.update(card["source_refs"])
            cards.append(
                {
                    k: card[k]
                    for k in (
                        "id",
                        "name",
                        "name_zh",
                        "arcana",
                        "suit",
                        "rank",
                        "title",
                        "thoth_title",
                        "thoth_title_zh",
                        "aliases",
                        "correspondence",
                        "keywords",
                        "primary_meanings",
                        "primary_source_ref",
                        "image_basis",
                        "core_meaning",
                        "constructive_expression",
                        "strained_expression",
                        "scene_applications",
                        "source_refs",
                        "cross_tradition_mapping",
                    )
                    if k in card
                }
            )
        return {
            "deck_profile": self.deck_profile,
            "knowledge_version": self.version,
            "review_status": self.pack["review_status"],
            "cards": cards,
            "sources": [self.sources[r] for r in sorted(refs)],
            "method": self.pack.get("quality_method", {}),
        }


def public_facts(facts):
    return {key: value for key, value in facts.items() if key != "audit_shuffle"}
