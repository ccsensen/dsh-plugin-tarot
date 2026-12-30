"""Per-profile local storage and the public six-spread contract."""
import json
import os
import logging
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from . import tarot_time
from .config import Settings, local_settings
from .contract import (CACHE_SECONDS, _cache_key, _matter_cache_key, _iso, _matter_id, _normalized,
                       _validate_cast, parse_reading)
from .direction import NO_RESULT, _verified_direction
from .element_analysis import validate_element_adjacency, ElementAdjacencyError
from .errors import QueryError
from .frontend import build_frontend
from .knowledge import Knowledge
from .llm import DeepSeek
from .local_report import LocalReport
from .models import PrepareInput, FollowupInput, RetryInput
from . import tarot_analysis
from .followup import forbids_draw, implicit_followup, referenced_ids, refers_to_cards, spread_reference
from .service import Service
from .store import Store, digest, encode
from .trend import validate_trend, TrendViolation


logger = logging.getLogger(__name__)


@contextmanager
def directory_lock(directory):
    # Serialize check-and-draw across separate MCP processes. This lock uses
    # a separate file, leaving the history DB free to commit rule snapshots.
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = sqlite3.connect(directory / "process.sqlite3", timeout=4)
    try:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            raise QueryError("当前牌阵正在处理，请稍后重试。", code="TAROT_BUSY") from exc
        yield
    finally:
        lock.close()


class Plugin:
    def __init__(self, directory, profile, *, generate=True, session_id=None):
        self.profile = profile
        self.session_id = session_id
        self.store = Store(directory / "history.sqlite3")
        self.store.recover()
        with self.store.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS requests(
                    record TEXT PRIMARY KEY REFERENCES operations(id),
                    event TEXT UNIQUE NOT NULL, cache_key TEXT NOT NULL,
                    draft TEXT NOT NULL, info TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS reuse_key ON requests(cache_key);
            """)
        # Reading history never depends on a live gateway.
        settings = local_settings(directory) if generate else Settings(data_home=directory)
        model = DeepSeek(settings) if settings.model else LocalReport()
        self.mode = "model" if settings.model else "local_rules"
        self.service = Service(settings, self.store, Knowledge(), model)

    def original(self, cast_id):
        with self.store.connect() as db:
            item = db.execute("""SELECT r.*, c.id, c.created FROM requests r
                JOIN operations o ON o.id=r.record JOIN casts c ON c.id=o.cast_id
                WHERE o.kind='read' AND c.id=? AND c.profile=?""", (cast_id, self.profile)).fetchone()
        if not item:
            raise QueryError("当前分区未找到原牌阵", code="TAROT_CAST_NOT_FOUND", status=404)
        self.store.cast(cast_id, self.profile)
        return item

    def active(self, key, now):
        with self.store.connect() as db:
            row = db.execute("""SELECT c.id, c.created FROM requests r
                JOIN operations o ON o.id=r.record JOIN casts c ON c.id=o.cast_id
                WHERE o.kind='read' AND c.profile=? AND r.cache_key=?
                ORDER BY c.created DESC, c.rowid DESC LIMIT 1""", (self.profile, key)).fetchone()
            if row is None or row["created"] + CACHE_SECONDS <= now:
                return None
            return row["id"]

    def require_active(self, row):
        if self.active(row["cache_key"], time.time()) != row["id"]:
            raise QueryError("原牌阵已过期或被替换。可查历史，请确认是否重抽。", code="TAROT_FOLLOWUP_EXPIRED")

    def request(self, record):
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM requests WHERE record=?", (record,)).fetchone()
        if not row:
            raise QueryError("找不到该记录。", code="RECORD_NOT_FOUND")
        return row

    def interpretation_history(self, cast_id, record):
        # Bound the list to the selected operation. A later follow-up must not
        # alter an older page, even if both records have the same timestamp.
        with self.store.connect() as db:
            rows = db.execute("""
                SELECT o.id, o.attempt_id, o.state, o.created, r.info, r.draft
                FROM operations o JOIN requests r ON r.record=o.id
                WHERE o.profile=? AND o.cast_id=?
                  AND o.rowid <= (SELECT rowid FROM operations WHERE id=? AND profile=?)
                ORDER BY o.created DESC, o.rowid DESC
            """, (self.profile, cast_id, record, self.profile)).fetchall()
        history = []
        for row in rows:
            info = json.loads(row["info"])
            history.append({
                "interpretation_id": row["attempt_id"] or row["id"],
                "request_id": info.get("product_request_id") or row["id"],
                "question": info.get("current_question") or json.loads(row["draft"])["question"],
                "status": row["state"], "created_at": row["created"],
                "attempt_id": None if row["state"] == "succeeded" else row["attempt_id"],
            })
        return history

    def lookup(self, record, *, persist=False):
        row = self.request(record)
        result = self.service.result(record, self.profile)
        if not result.get("facts"):
            error = result.get("error") or {}
            raise QueryError(error.get("message","尚未完成抽牌"), code=error.get("code","NO_CAST"))
        draft = json.loads(row["draft"])
        cast_id, _ = _validate_cast(result, draft)
        base = self.original(cast_id)
        info = json.loads(row["info"])
        request_hash = info.pop("_request_hash", None)
        extra = info.pop("additional_analysis", None)
        # Older plugin receipts exposed spread_selection in both original views.
        # Preserve those receipts, but consume new suggestions before building metadata.
        suggestion = info.pop("spread_suggestion", info.get("spread_selection"))
        warnings = info.pop("analysis_warnings", [])
        # The service session is a private storage key, never a display id.
        info.setdefault("session_id", self.session_id)
        info.setdefault("source", "current_conversation" if info["session_id"] else "standalone")
        info.setdefault("product_request_id", record)
        history = self.interpretation_history(cast_id, record)
        metadata = {**(result.get("metadata") or {}), **info,
                    "cache_expires_at":_iso(base["created"] + CACHE_SECONDS)}
        original = {**result, "metadata":metadata}
        if persist and extra is None and result["status"] == "succeeded":
            prior_info = json.loads(base["info"])
            same_matter = (prior_info.get("matter_id") == info.get("matter_id")) if info["reused"] else None
            reuse = {"matter_id": info["matter_id"], "reused": info["reused"], "same_matter": same_matter,
                     "reason": info["reuse_reason"]}
            try:
                extra = tarot_analysis.summarize(
                    original, window=info.get("time_range"), inherited=info.get("time_range_inherited", False),
                    reading=json.loads(base["draft"]), followup=info["current_question"] if info["reused"] else None,
                    selection=suggestion, reuse=reuse, warnings=warnings,
                    integrity={"valid": True, "cast_id": cast_id, "usable_for_interpretation": True,
                               "card_count": len(result["facts"]["cards"])})
                if draft.get("parent_cast_id"):
                    extra["analysis"]["recast_check"] = {
                        "parent_cast_id": draft["parent_cast_id"], "ownership_verified": True,
                        "same_session": True, "recast_allowed": True}
                with self.store.connect(write=True) as db:
                    db.execute("UPDATE requests SET info=? WHERE record=?",
                               (encode({**info, "_request_hash": request_hash, "additional_analysis": extra}), record))
            except Exception:
                logger.exception("Tarot supplemental analysis unavailable")
                extra = {"schema_version":"1.0", "rule_version":"1.0", "status":"failed",
                         "applied_rules":[], "analysis":{}, "warnings":["附加分析暂不可用。"]}
        dual = {"original_json": original, "frontend_json": build_frontend(original, history=history)}
        return {"ok": True, "system": "tarot", "tool": "tarot_read_v1",
                "chart_id": cast_id, "record_id": record, "conversation_id": info["session_id"],
                "created_at": history[0]["created_at"], "context": {"matter": info["current_question"][:300]},
                "raw_hash": digest(dual), "result": dual,
                **({"additional_analysis": extra} if extra else {})}

    def implicit_cast(self, text, host_history=()):
        """Only a genuinely empty session may fall through to normal selection."""
        ids = referenced_ids(text)
        if len(ids) == 1:
            # prepare() validates ownership, expiry and the original conditions.
            return ids.pop()
        if len(ids) > 1:
            raise QueryError("请确认追问的原牌阵编号。", code="TAROT_FOLLOWUP_REQUIRED")

        # Look up labels before filtering on age. An expired spread is still
        # a valid reference, even though we cannot interpret it again.
        references = {"question": set(), "spread": set()}

        def match(row):
            kind = spread_reference(text, row)
            if kind:
                references[kind].add(row["cast_id"])

        with self.store.connect() as db:
            latest = db.execute("""
                SELECT o.cast_id, o.created FROM operations o
                JOIN requests r ON r.record=o.id
                WHERE o.profile=? AND o.state='succeeded' AND o.cast_id IS NOT NULL
                ORDER BY o.created DESC, o.rowid DESC LIMIT 1""", (self.profile,)).fetchone()
            labels = db.execute("""
                SELECT c.id AS cast_id, json_extract(r.draft,'$.question') AS question,
                       json_extract(r.draft,'$.template_id') AS template_id
                FROM casts c JOIN operations o ON o.cast_id=c.id AND o.profile=c.profile
                JOIN requests r ON r.record=o.id
                WHERE c.profile=? AND o.kind='read' AND json_valid(r.draft)""", (self.profile,))
            local_ids = set()
            for row in labels:
                local_ids.add(row["cast_id"])
                match(dict(row))
            if not local_ids and not host_history:
                if latest or db.execute("SELECT 1 FROM casts WHERE profile=? LIMIT 1", (self.profile,)).fetchone():
                    raise QueryError("请确认追问的原牌阵编号。", code="TAROT_FOLLOWUP_REQUIRED")
                if forbids_draw(text):
                    raise QueryError("当前会话没有原牌阵，未抽新牌。", code="TAROT_FOLLOWUP_REQUIRED")
                return None

        # The latest successful interpretation may concern an older spread.
        # Its timestamp determines conversational context, never the expiry.
        last_id, last_time = (latest["cast_id"], latest["created"]) if latest else (None, 0)
        replaced = set()
        for row in host_history:
            match(row)
            if row.get("parent_cast_id"):
                replaced.add(row["parent_cast_id"])
            if row.get("last_used", 0) > last_time:
                last_id, last_time = row["cast_id"], row["last_used"]

        # Keep the existing local validation and pagination for live choices.
        # Host receipts are hints only. The Hub rechecks any selected host ID.
        now = time.time()
        active = set()
        query = {"limit": 30, "date_from": now - CACHE_SECONDS}
        while True:
            page = self.history(query)
            active.update(item["cast_id"] for item in page["items"] if item["active"])
            if not page["next_cursor"]:
                break
            query["cursor"] = page["next_cursor"]
        for row in host_history:
            if row["cast_id"] not in local_ids and (row.get("expires") is None or row["expires"] > now * 1000):
                active.add(row["cast_id"])
        active.difference_update(replaced)

        # The original question can distinguish two draws of the same template.
        named = references["question"] or references["spread"]
        if named:
            active.intersection_update(named)
        elif last_id and last_id not in active:
            # Never silently substitute a different spread for the last one.
            active.clear()
        if not active:
            raise QueryError("原牌阵已过期或被替换。可查历史，请确认是否重抽。", code="TAROT_FOLLOWUP_EXPIRED")
        if len(active) != 1:
            raise QueryError("请确认追问的原牌阵编号。", code="TAROT_FOLLOWUP_REQUIRED")
        return active.pop()

    async def submit(self, args, turn, retry=False, user_text="", call_id=None, host_history=False):
        # A retry of one DSH tool call keeps its original interpretation.
        # MCP callers without host IDs retain their previous turn-based key.
        event = digest([turn, call_id, retry]) if call_id else digest([turn, args, retry])
        request_hash = digest(args) if call_id else None
        implicit = False
        with self.store.connect() as db:
            existing = db.execute("SELECT record,info FROM requests WHERE event=?", (event,)).fetchone()
        if existing:
            if call_id and json.loads(existing["info"]).get("_request_hash") != request_hash:
                raise QueryError("同一调用编号的参数发生变化", code="CALL_CONFLICT", status=409)
            record = existing["record"]
            await self.service.execute(record, self.profile, 120000)
            return self.lookup(record)
        host = dict(profile_id=self.profile, session_id=self.profile, source_event_id=event, call_id=event)
        if retry:
            row = self.request(args["record_id"])
            old = self.service.result(row["record"], self.profile)
            self.require_active(self.original(old["cast_id"]))
            draft, info, key = json.loads(row["draft"]), json.loads(row["info"]), row["cache_key"]
            info.pop("additional_analysis", None)
            if "spread_selection" in info:
                info.setdefault("spread_suggestion", info.pop("spread_selection"))
            info.update(reused=True, reuse_reason="retry", interpretation_mode=self.mode)
            op = self.service.retry(old["cast_id"], RetryInput(host=host, attempt_id=old["interpretation_id"]))
        else:
            if (user_text and not args.get("followup_cast_id") and not args.get("parent_cast_id")
                    and not args.get("recast_reason")
                    and implicit_followup(user_text) and refers_to_cards(user_text)):
                if host_history is True and not referenced_ids(user_text):
                    return {"ok": False, "code": "HOST_FOLLOWUP"}
                cast_id = self.implicit_cast(user_text, host_history or ())
                if cast_id:
                    implicit = True
                    args = {**args, "followup_cast_id": cast_id}
            try:
                op, draft, key, info = await self.prepare(args, host, implicit=implicit)
            except QueryError as exc:
                if implicit and host_history and exc.code == "TAROT_CAST_NOT_FOUND":
                    return {"ok": False, "code": "HOST_FOLLOWUP", "cast_id": args["followup_cast_id"]}
                raise
        record = op["request_id"]
        if call_id:
            info["_request_hash"] = request_hash
        info.update(session_id=self.session_id, source="current_conversation" if self.session_id else "standalone",
                    product_request_id=call_id or record)
        with self.store.connect(write=True) as db:
            db.execute("INSERT INTO requests VALUES (?,?,?,?,?)", (record,event,key,encode(draft),encode(info)))
        await self.service.execute(record, self.profile, 120000)
        return self.lookup(record, persist=True)

    async def prepare(self, body, host, *, implicit=False):
        reading, source = parse_reading(body)
        followup = body.get("followup_cast_id")
        parent = reading.get("parent_cast_id")
        if (followup and parent) or bool(parent) != bool(str(body.get("recast_reason") or "").strip()):
            raise QueryError("追问与重抽不能同时指定，重抽须提供原牌阵编号和原因。")
        previous = None
        if followup or parent:
            base = self.original(followup or parent)
            if followup:
                self.require_active(base)
            prior = json.loads(base["draft"])
            for field in ("template_id","orientation_policy","scene","context","option_a","option_b"):
                if parent and field in ("option_a","option_b") and reading["template_id"] != prior["template_id"]:
                    continue
                if body.get(field) in (None, ""):
                    reading[field] = prior[field]
                elif followup and _normalized(reading[field]) != _normalized(prior[field]):
                    raise QueryError("追问条件已改变，请作为新事项提交。", code="TAROT_FOLLOWUP_CONFLICT")
            previous = prior.get("time_range")
            if not body.get("template_id"):
                source = "original_cast"
        now = time.time()
        warnings = []
        scoped = body.get("time_range") is not None
        try:
            window = tarot_time.resolve(body.get("time_range"), reading["question"], now, previous, direct_input=False)
        except Exception as exc:
            if scoped:
                raise
            warnings.append(f"请确认观察范围：{exc}" if isinstance(exc, QueryError) else "观察范围暂无法确定。")
            window = previous
        if followup and window != previous:
            if not previous or not window or any(window[k] != previous[k] for k in ("start_date","end_date")):
                raise QueryError("观察周期已改变，请作为新事项提交。", code="TAROT_FOLLOWUP_CONFLICT")
            window = previous
        # As in guocuicui, unscoped A/B inputs describe the question. Only
        # the suggestion uses them to choose a different spread.
        source, suggestion = await tarot_analysis.selection(
            self.service.model, reading, window, source, warnings,
            inherited=bool(followup), structured=scoped)
        if implicit:
            source = json.loads(base["info"]).get("selection_source", source)
        reading["time_range"] = window
        identity = prior if followup else reading
        matter_id = _matter_id(self.profile, self.profile, identity)
        # Plain v1 uses the spread key. Explicit observation periods use the
        # matter key. Always honor the key stored for an existing reference.
        legacy_key = _matter_cache_key(self.profile, self.profile, identity)
        key = legacy_key if scoped else _cache_key(self.profile, self.profile, identity)
        if followup or (parent and prior["template_id"] == reading["template_id"]
                        and prior["orientation_policy"] == reading["orientation_policy"]
                        and prior.get("time_range") == window):
            key = base["cache_key"]
        # A change of subject cancels implicit binding, not the one-hour spread cache.
        cached = None if parent else self.active(key, now)
        if not (cached or parent or followup or scoped):
            candidate = self.active(legacy_key, now)
            if candidate and not json.loads(self.original(candidate)["draft"]).get("time_range"):
                cached, key = candidate, legacy_key
        if followup and cached != followup:
            raise QueryError("追问原牌阵不可用，请确认是否重抽。", code="TAROT_FOLLOWUP_EXPIRED")
        same = bool(cached and json.loads(self.original(cached)["info"]).get("matter_id") == matter_id)
        if cached and not followup and not same:
            warnings.append("本次按原有一小时规则复用同牌阵，但问题、背景或选项已变化，请先确认是否需要另起。")
        inherited = bool(window and (followup or window is previous or same))
        if cached:
            if inherited:
                window = json.loads(self.original(cached)["draft"]).get("time_range")
            question = reading["question"]
            if window and (scoped or followup):
                question = tarot_time.constrain(question,window,4000)
            op = self.service.followup(cached, FollowupInput(host=host, question=question))
        else:
            payload = dict(reading)
            # Inferred windows are advisory. Only an explicit time_range may
            # extend the engine input and consume part of the context limit.
            if scoped:
                payload["context"] = tarot_time.constrain(reading["context"], window, 8000)
            else:
                payload.pop("time_range", None)
            advisory_options = (not scoped and not body.get("template_id")
                                and bool(reading["option_a"] or reading["option_b"]))
            op = self.service.prepare(PrepareInput.model_validate(
                {"host": host, "reading": payload}, context={"advisory_options": advisory_options}))
        info = dict(reused=bool(cached), selection_source=source, spread_suggestion=suggestion,
                    interpretation_mode=self.mode, matter_id=matter_id,
                    current_question=reading["question"], current_context=reading["context"],
                    time_range=window, time_range_inherited=inherited,
                    trend_guidance=tarot_time.instruction(window),
                    reuse_reason=("implicit_followup" if implicit else "explicit_followup" if followup
                                  else "explicit_recast" if parent else "same_question" if same
                                  else "spread_cache" if cached else "new_cast"))
        if warnings:
            info["analysis_warnings"] = warnings
        return op, reading, key, info

    def history(self, args):
        listing = self.store.history(self.profile, **args)
        with self.store.connect() as db:
            for item in listing["items"]:
                row = db.execute("""SELECT id,state FROM operations WHERE cast_id=? AND profile=?
                                    ORDER BY created DESC,rowid DESC LIMIT 1""",
                                 (item["cast_id"],self.profile)).fetchone()
                item.update(record_id=row["id"], status=row["state"])
                base = self.original(item["cast_id"])
                item["active"] = self.active(base["cache_key"],time.time()) == item["cast_id"]
        return {"ok":True, **listing}

    def review(self, args):
        result = self.lookup(args["record_id"])["result"]["original_json"]
        self.require_active(self.original(result["cast_id"]))
        if result["status"] != "succeeded" or not result["report"]:
            raise QueryError("请先重试原牌阵解读。", code="TAROT_READING_UNAVAILABLE")
        text = _verified_direction(args["text"],result,repair=True)
        if text == NO_RESULT:
            raise QueryError("牌面方向冲突，请核对逐牌报告。",code="DIRECTION_MISMATCH")
        try:
            validate_element_adjacency({"summary":text}, result["facts"], result["metadata"]["element_analysis"])
            validate_trend({"summary":text},result["metadata"]["time_range"])
        except (TrendViolation, ElementAdjacencyError) as exc:
            raise QueryError("请核对牌位邻接关系或趋势观察范围。",code="REVIEW_REQUIRED") from exc
        return {"ok":True,"text":text,"changed":text != args["text"]}


async def dispatch(request):
    profile = digest(request["profile"])
    root = os.getenv("TAROT_PLUGIN_DATA_DIR") or "~/.local/share/dsh-plugin-tarot"
    directory = Path(root).expanduser() / profile
    name,args = request["name"],request["args"]
    generating = name in ("tarot_read_v1", "tarot__retry")
    with directory_lock(directory):
        session_id = None
        if request["profile"].startswith("dsh/"):
            # Existing DSH installations already partition by [account, session].
            binding = request["profile"][4:]
            try:
                parts = json.loads(binding)
            except ValueError:
                parts = None
            session_id = parts[1] if isinstance(parts, list) and len(parts) == 2 else binding
        plugin = Plugin(directory, profile, generate=generating, session_id=session_id)
        try:
            if generating:
                text = request.get("source") if request["profile"].startswith("dsh/") else ""
                return await plugin.submit(args, request["turn"], retry=name=="tarot__retry", user_text=text,
                                           call_id=request.get("call_id"), host_history=request.get("host_history", False))
            if name=="tarot__history":
                return plugin.history(args)
            if name=="tarot__result_read":
                return plugin.lookup(args["record_id"])
            if name=="tarot__check_reply":
                return plugin.review(args)
            raise QueryError("未知工具。")
        finally:
            await plugin.service.close()
