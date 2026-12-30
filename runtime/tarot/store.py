"""Short SQLite transactions; no network work runs while a write lock is held."""

import base64
import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .errors import DomainError


RULE_FIELDS = ("card_combinations", "element_analysis", "orientation_analysis", "analysis_features")


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def new_id(prefix):
    return f"{prefix}_{uuid.uuid4().hex}"


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = path
        self.knowledge_root = path.parent
        with self.connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise RuntimeError(f"Unsupported database version: {version}")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS casts (
                  id TEXT PRIMARY KEY, profile TEXT NOT NULL, created REAL NOT NULL,
                  facts TEXT NOT NULL, hash TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS operations (
                  id TEXT PRIMARY KEY, business_key TEXT UNIQUE NOT NULL,
                  profile TEXT NOT NULL, kind TEXT NOT NULL, host TEXT NOT NULL,
                  input TEXT NOT NULL, input_hash TEXT NOT NULL, created REAL NOT NULL,
                  deadline REAL NOT NULL, state TEXT NOT NULL DEFAULT 'prepared',
                  cast_id TEXT REFERENCES casts(id), attempt_id TEXT, error TEXT);
                CREATE TABLE IF NOT EXISTS attempts (
                  id TEXT PRIMARY KEY, request_id TEXT UNIQUE REFERENCES operations(id),
                  cast_id TEXT NOT NULL REFERENCES casts(id), state TEXT NOT NULL,
                  created REAL NOT NULL, finished REAL, report TEXT, metadata TEXT, error TEXT);
                CREATE INDEX IF NOT EXISTS casts_profile_created ON casts(profile,created DESC);
                CREATE INDEX IF NOT EXISTS attempts_cast ON attempts(cast_id,created);
                CREATE TRIGGER IF NOT EXISTS casts_immutable BEFORE UPDATE ON casts
                  BEGIN SELECT RAISE(ABORT, 'cast facts are immutable'); END;
                PRAGMA user_version=1;
            """)
        path.chmod(0o600)

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path, timeout=2, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA busy_timeout=2000")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except BaseException:
            if write:
                db.rollback()
            raise
        finally:
            db.close()

    def prepare(
        self, host: dict, kind: str, payload: dict, remaining_ms: int, cast_id=None, resolved_payload=None
    ):
        key = digest([host["profile_id"], host["session_id"], host["source_event_id"], kind, cast_id])
        fingerprint = digest(payload)
        with self.connect(write=True) as db:
            existing = db.execute("SELECT * FROM operations WHERE business_key=?", (key,)).fetchone()
            if existing:
                if existing["input_hash"] != fingerprint:
                    raise DomainError("IDEMPOTENCY_CONFLICT", "同一业务请求的参数不能改变；请先查看已有记录")
                return dict(existing)
            if cast_id:
                self._cast(db, cast_id, host["profile_id"])
            request_id = new_id("req")
            now = time.time()
            db.execute(
                "INSERT INTO operations(id,business_key,profile,kind,host,input,input_hash,created,deadline,cast_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    request_id,
                    key,
                    host["profile_id"],
                    kind,
                    encode(host),
                    encode(resolved_payload if resolved_payload is not None else payload),
                    fingerprint,
                    now,
                    now + remaining_ms / 1000,
                    cast_id,
                ),
            )
            return dict(db.execute("SELECT * FROM operations WHERE id=?", (request_id,)).fetchone())

    def operation(self, request_id, profile):
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM operations WHERE id=? AND profile=?", (request_id, profile)
            ).fetchone()
        if not row:
            raise DomainError("NOT_FOUND", "请求不存在", 404)
        result = dict(row)
        result["input"] = json.loads(result["input"])
        return result

    def _validate_facts(self, cast_id, facts, payload, packs=None):
        # Knowledge uses the store's digest helper. Load the original frozen version,
        # independent of any mutable objects returned by the draw function.
        from .knowledge import Knowledge

        reading = dict(payload)
        version = reading.pop("_knowledge_version", None)
        reading.pop("_generation_policy", None)
        if not isinstance(version, str):
            raise DomainError("INVALID_SPREAD", "原始起牌请求缺少知识版本")
        pack = packs.get(version) if packs is not None else None
        if pack is None:
            pack = Knowledge.frozen(self.knowledge_root, version)
            if packs is not None:
                packs[version] = pack
        pack.validate_cast(cast_id, reading, facts)

    def _stored_facts(self, db, row, packs=None):
        # An internally consistent hash does not prove that an old draw was valid.
        original = db.execute(
            """SELECT o.input FROM attempts a JOIN operations o ON o.id=a.request_id
               WHERE a.cast_id=? AND o.profile=? AND o.kind='read'""",
            (row["id"], row["profile"]),
        ).fetchone()
        if original is None:
            raise DomainError("INVALID_SPREAD", "无法核对原始起牌请求")
        try:
            facts = json.loads(row["facts"])
            payload = json.loads(original["input"])
        except (TypeError, ValueError) as exc:
            raise DomainError("FACTS_CORRUPTED", "牌阵记录损坏，停止解释", 500) from exc
        if digest(facts) != row["hash"]:
            raise DomainError("FACTS_CORRUPTED", "牌阵摘要不一致，停止解释", 500)
        self._validate_facts(row["id"], facts, payload, packs)
        return facts

    def _cast(self, db, cast_id, profile):
        row = db.execute("SELECT * FROM casts WHERE id=? AND profile=?", (cast_id, profile)).fetchone()
        if not row:
            raise DomainError("NOT_FOUND", "牌阵不存在", 404)
        return self._stored_facts(db, row)

    def cast(self, cast_id, profile):
        with self.connect() as db:
            facts = self._cast(db, cast_id, profile)
            rows = db.execute(
                "SELECT * FROM attempts WHERE cast_id=? ORDER BY created,id", (cast_id,)
            ).fetchall()
        attempts = []
        for row in rows:
            item = dict(row)
            for key in ("report", "metadata", "error"):
                item[key] = json.loads(item[key]) if item[key] else None
            attempts.append(item)
        return {"facts": facts, "attempts": attempts}

    def claim(self, request_id, profile, make_facts):
        """Return an attempt only for the owner of a previously prepared operation."""
        with self.connect(write=True) as db:
            op = db.execute(
                "SELECT * FROM operations WHERE id=? AND profile=?", (request_id, profile)
            ).fetchone()
            if not op:
                raise DomainError("NOT_FOUND", "请求不存在", 404)
            if op["state"] != "prepared":
                return None
            if op["deadline"] <= time.time():
                db.execute(
                    "UPDATE operations SET state='timed_out',error=? WHERE id=?",
                    (encode({"code": "DEADLINE_EXCEEDED", "message": "请求已超时，尚未抽牌"}), request_id),
                )
                return None
            cast_id = op["cast_id"]
            try:
                if cast_id is None:
                    cast_id = new_id("cast")
                    facts = make_facts(cast_id, json.loads(op["input"]))
                    self._validate_facts(cast_id, facts, json.loads(op["input"]))
                else:
                    self._cast(db, cast_id, profile)
            except DomainError as exc:
                if exc.code not in ("INVALID_SPREAD", "FACTS_CORRUPTED"):
                    raise
                # Commit the failure without creating a cast or an attempt. Raising
                # here would roll it back and allow this operation to draw again.
                db.execute(
                    "UPDATE operations SET state='failed',error=? WHERE id=?",
                    (encode({"code": exc.code, "message": exc.message}), request_id),
                )
                return None
            if op["cast_id"] is None:
                db.execute(
                    "INSERT INTO casts VALUES(?,?,?,?,?)",
                    (cast_id, profile, time.time(), encode(facts), digest(facts)),
                )
            attempt_id = new_id("attempt")
            db.execute(
                "INSERT INTO attempts(id,request_id,cast_id,state,created) VALUES(?,?,?,'running',?)",
                (attempt_id, request_id, cast_id, time.time()),
            )
            db.execute(
                "UPDATE operations SET state='running',cast_id=?,attempt_id=? WHERE id=?",
                (cast_id, attempt_id, request_id),
            )
            return attempt_id

    def save_rule_metadata(self, request_id, attempt_id, snapshot):
        """Commit once before generation. Never replace a previous snapshot."""
        with self.connect(write=True) as db:
            updated = db.execute(
                """UPDATE attempts SET metadata=?
                   WHERE id=? AND request_id=? AND state='running' AND metadata IS NULL
                     AND EXISTS (SELECT 1 FROM operations
                                 WHERE id=? AND attempt_id=? AND state='running')""",
                (encode(snapshot), attempt_id, request_id, request_id, attempt_id),
            )
            return updated.rowcount == 1

    def finish(self, request_id, state, report=None, metadata=None, error=None):
        with self.connect(write=True) as db:
            op = db.execute("SELECT * FROM operations WHERE id=?", (request_id,)).fetchone()
            if not op or op["state"] not in ("prepared", "running"):
                return False
            if op["attempt_id"]:
                attempt = db.execute(
                    "SELECT metadata FROM attempts WHERE id=? AND request_id=? AND state='running'",
                    (op["attempt_id"], request_id),
                ).fetchone()
                if not attempt:
                    return False
                if attempt["metadata"]:
                    # The pre-model snapshot is authoritative even on timeout or cancellation.
                    saved = json.loads(attempt["metadata"])
                    metadata = {**(metadata or {}), **saved}
                db.execute(
                    "UPDATE attempts SET state=?,finished=?,report=?,metadata=?,error=? WHERE id=? AND state='running'",
                    (
                        state,
                        time.time(),
                        encode(report) if report else None,
                        encode(metadata) if metadata else None,
                        encode(error) if error else None,
                        op["attempt_id"],
                    ),
                )
            db.execute(
                "UPDATE operations SET state=?,error=? WHERE id=?",
                (state, encode(error) if error else None, request_id),
            )
            return True

    def recover(self):
        """Called only after obtaining the exclusive process lock for this data directory."""
        with self.connect(write=True) as db:
            error = encode({"code": "INTERRUPTED", "message": "服务中断；原牌阵已保存，可重试解读"})
            db.execute(
                "UPDATE attempts SET state='interrupted',finished=?,error=? WHERE state='running'",
                (time.time(), error),
            )
            db.execute("UPDATE operations SET state='interrupted',error=? WHERE state='running'", (error,))

    def history(self, profile, query="", limit=10, cursor=None, date_from=0, date_to=1e20):
        pattern = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        last = None
        before_time, before_id = 1e20, "\uffff"
        if cursor:
            try:
                before_time, before_id = json.loads(base64.urlsafe_b64decode(cursor))
                if not isinstance(before_time, (int, float)) or not isinstance(before_id, str):
                    raise ValueError()
            except Exception:
                raise DomainError("INVALID_CURSOR", "历史游标无效", 422) from None
        if date_from > date_to:
            raise DomainError("INVALID_RANGE", "开始时间不能晚于结束时间", 422)
        items = []
        packs = {}
        cursor = None
        with self.connect() as db:
            rows = db.execute(
                """SELECT * FROM casts WHERE profile=? AND json_valid(facts)
                   AND json_extract(facts,'$.reading.question') LIKE ? ESCAPE '\\'
                   AND (created,id)<(?,?) AND created>=? AND created<=? ORDER BY created DESC,id DESC""",
                (profile, pattern, before_time, before_id, date_from, date_to),
            )
            # Paginate valid records only, so a broken legacy cast cannot hide the next page.
            for row in rows:
                try:
                    facts = self._stored_facts(db, row, packs)
                except DomainError as exc:
                    if exc.code not in ("INVALID_SPREAD", "FACTS_CORRUPTED"):
                        raise
                    continue
                if len(items) == limit:
                    cursor = base64.urlsafe_b64encode(encode(last).encode()).decode()
                    break
                last = [row["created"], row["id"]]
                items.append({
                    "cast_id": row["id"],
                    "created_at": facts["created_at"],
                    "question": facts["reading"]["question"],
                    "template_id": facts["reading"]["template_id"],
                })
        return {"items": items, "next_cursor": cursor}
