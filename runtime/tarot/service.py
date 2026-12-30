import asyncio
import json
import sqlite3
import time

from .analysis_features import analyze
from .element_analysis import ElementAdjacencyError, analyze_elements, element_result, validate_element_adjacency
from .orientation_analysis import analyze_orientation
from .card_combinations import analyze_combinations
from .errors import DomainError
from .knowledge import Knowledge, public_facts, reading_knowledge
from .llm import DirectionMismatch, ModelOutputError, safe_output_failure, validate_directions, validate_report
from .render import read_snapshot, render, snapshot_metadata
from .store import RULE_FIELDS
from .trend import TrendViolation, validate_trend
from .report_policy import policy, previous_report, resolve_policy


class Service:
    def __init__(self, settings, store, knowledge, model):
        selected = policy(settings.report_version, settings.generation_strategy)
        if selected.get("features_version") == "gd-rws-features-2":
            knowledge = knowledge.with_quality_method()
        self.settings, self.store, self.knowledge, self.model = settings, store, knowledge, model
        self.store.knowledge_root = settings.data_home
        knowledge.freeze(settings.data_home)
        self.knowledge_profiles = {"rws-gd-v1": knowledge}
        self.tasks = {}
        self.pending_finishes = {}
        self.capacity = 2

    def budget(self, remaining):
        return min(remaining, int(self.settings.deadline_seconds * 1000))

    def knowledge_for(self, deck_profile="rws-gd-v1"):
        if deck_profile not in ("rws-gd-v1", "thoth-v1"):
            raise DomainError("DECK_PROFILE_UNSUPPORTED", "未知塔罗体系", 422)
        if deck_profile not in self.knowledge_profiles:
            knowledge = Knowledge(self.settings.knowledge_home, deck_profile=deck_profile)
            knowledge.freeze(self.settings.data_home)
            self.knowledge_profiles[deck_profile] = knowledge
        return self.knowledge_profiles[deck_profile]

    def generation_policy(self, deck_profile):
        if deck_profile == "thoth-v1":
            return policy("2.0", "thoth-symbolic-v5")
        return policy(self.settings.report_version, self.settings.generation_strategy)

    def prepare(self, body):
        reading = body.reading.model_dump()
        knowledge = self.knowledge_for(body.reading.deck_profile)
        knowledge.validate_significator(reading)
        selected = self.generation_policy(body.reading.deck_profile)
        if reading["parent_cast_id"]:
            self.store.cast(reading["parent_cast_id"], body.host.profile_id)
        op = self.store.prepare(
            body.host.model_dump(),
            "read",
            reading,
            self.budget(body.remaining_ms),
            resolved_payload={
                **reading,
                "_knowledge_version": knowledge.version,
                "_generation_policy": selected,
            },
        )
        return self.result(op["id"], body.host.profile_id)

    def followup(self, cast_id, body):
        cast = self.store.cast(cast_id, body.host.profile_id)
        successes = [a for a in cast["attempts"] if a["state"] == "succeeded"]
        target = body.interpretation_id or (successes[-1]["id"] if successes else None)
        if target and not any(a["id"] == target for a in successes):
            raise DomainError("REPORT_NOT_FOUND", "指定报告不属于本牌阵或尚未成功", 404)
        # Resolve the default report only on first prepare; retries must not shift to newer reports.
        payload = {"question": body.question, "interpretation_id": body.interpretation_id}
        op = self.store.prepare(
            body.host.model_dump(),
            "followup",
            payload,
            self.budget(body.remaining_ms),
            cast_id,
            resolved_payload={
                **payload,
                "interpretation_id": target,
                "_generation_policy": self.generation_policy(
                    cast["facts"]["reading"].get("deck_profile", "rws-gd-v1")
                ),
            },
        )
        return self.result(op["id"], body.host.profile_id)

    def retry(self, cast_id, body):
        cast = self.store.cast(cast_id, body.host.profile_id)
        for attempt in cast["attempts"]:
            if attempt["state"] == "running":
                self.operation(attempt["request_id"], body.host.profile_id)
        cast = self.store.cast(cast_id, body.host.profile_id)
        attempt = next((a for a in cast["attempts"] if a["id"] == body.attempt_id), None)
        if not attempt:
            raise DomainError("ATTEMPT_NOT_FOUND", "尝试编号不属于本牌阵", 404)
        if attempt["state"] not in ("failed", "timed_out", "cancelled", "interrupted"):
            raise DomainError("NOT_RETRYABLE", "只能重试已失败、超时、取消或中断的解读")
        previous = self.store.operation(attempt["request_id"], body.host.profile_id)
        payload = {
            "attempt_id": body.attempt_id,
            "original_kind": previous["kind"],
            "original_input": previous["input"],
        }
        op = self.store.prepare(
            body.host.model_dump(), "retry", payload, self.budget(body.remaining_ms), cast_id
        )
        return self.result(op["id"], body.host.profile_id)

    def _finish(self, request_id, state, **payload):
        """Keep the original terminal result until storage can commit it, without regenerating."""
        if request_id in self.pending_finishes:
            state, payload = self.pending_finishes[request_id]
        try:
            committed = self.store.finish(request_id, state, **payload)
        except sqlite3.Error:
            self.pending_finishes[request_id] = (state, payload)
            return False
        self.pending_finishes.pop(request_id, None)
        return committed

    def operation(self, request_id, profile):
        op = self.store.operation(request_id, profile)
        if request_id in self.pending_finishes:
            state, payload = self.pending_finishes[request_id]
            if not self._finish(request_id, state, **payload) and request_id in self.pending_finishes:
                raise DomainError("STORAGE_UNAVAILABLE", "存储暂不可用；原牌阵保留，请查询原请求", 503)
            op = self.store.operation(request_id, profile)
        if op["state"] == "running" and request_id not in self.tasks:
            self._finish(
                request_id,
                "interrupted",
                error={"code": "INTERRUPTED", "message": "生成任务已结束但状态未提交；原牌阵保留，可重试"},
            )
            if request_id in self.pending_finishes:
                raise DomainError("STORAGE_UNAVAILABLE", "存储暂不可用；原牌阵保留，请查询原请求", 503)
            op = self.store.operation(request_id, profile)
        return op

    def result(self, request_id, profile):
        op = self.operation(request_id, profile)
        value = {
            "schema_version": "1.0",
            "status": op["state"],
            "request_id": request_id,
            "cast_id": op["cast_id"],
            "interpretation_id": op["attempt_id"],
            "facts": None,
            "report": None,
            "report_markdown": None,
            "metadata": None,
            "error": json.loads(op["error"]) if op["error"] else None,
            "recovery": None,
        }
        if op["cast_id"]:
            cast = self.store.cast(op["cast_id"], profile)
            value["facts"] = public_facts(cast["facts"])
            attempt = next((a for a in cast["attempts"] if a["id"] == op["attempt_id"]), None)
            if attempt and attempt.get("metadata"):
                value["metadata"] = {k: v for k, v in attempt["metadata"].items() if k != "markdown_snapshot"}
            if attempt and attempt["report"]:
                pack = Knowledge.frozen(self.settings.data_home, cast["facts"]["versions"]["knowledge"])
                report, metadata = attempt["report"], attempt["metadata"]
                markdown = (
                    read_snapshot(cast["facts"], report, metadata)
                    if report.get("report_version") == "2.0"
                    else render(cast["facts"], report, pack.sources.values())
                )
                value.update(
                    report=report,
                    metadata={k: v for k, v in (metadata or {}).items() if k != "markdown_snapshot"},
                    report_markdown=markdown,
                )
        if op["state"] not in ("succeeded", "prepared", "running"):
            value["recovery"] = {
                "action": "retry_interpretation" if op["cast_id"] else "new_request",
                "cast_id": op["cast_id"],
                "attempt_id": op["attempt_id"],
            }
        return value

    def get_cast(self, cast_id, profile, interpretation_id=None):
        cast = self.store.cast(cast_id, profile)
        attempts = cast["attempts"]
        if not interpretation_id:
            pending = [a for a in attempts if a["request_id"] in self.pending_finishes]
            for attempt in pending:
                self.operation(attempt["request_id"], profile)
            if pending:
                attempts = self.store.cast(cast_id, profile)["attempts"]
        if interpretation_id:
            attempt = next((a for a in attempts if a["id"] == interpretation_id), None)
            if not attempt:
                raise DomainError("REPORT_NOT_FOUND", "报告不存在", 404)
        else:
            successful = [a for a in attempts if a["state"] == "succeeded"]
            attempt = successful[-1] if successful else (attempts[-1] if attempts else None)
        value = (
            self.result(attempt["request_id"], profile) if attempt else {"facts": public_facts(cast["facts"])}
        )
        attempts = self.store.cast(cast_id, profile)["attempts"]
        value["attempts"] = [{k: a[k] for k in ("id", "state", "created", "request_id")} for a in attempts]
        return value

    async def execute(self, request_id, profile, remaining_ms):
        op = self.operation(request_id, profile)
        if op["state"] == "prepared":
            if len(self.tasks) + len(self.pending_finishes) >= self.capacity:
                raise DomainError("BUSY", "当前解读容量已满，请通过原request_id重试", 429)

            # No await before claim/task registration: competing HTTP calls cannot both own the operation.
            def draw(cast_id, payload):
                payload = dict(payload)
                version = payload.pop("_knowledge_version")
                payload.pop("_generation_policy", None)
                return Knowledge.frozen(self.settings.data_home, version).draw(cast_id, payload)

            attempt = self.store.claim(request_id, profile, draw)
            if attempt:
                deadline = min(op["deadline"], time.time() + self.budget(remaining_ms) / 1000)
                self.tasks[request_id] = asyncio.create_task(self._run(request_id, profile, deadline))
        task = self.tasks.get(request_id)
        if task:
            # A duplicate waiter must not cancel the shared generation accidentally.
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                if not task.cancelled():
                    raise
                self._finish(request_id, "cancelled", error={"code": "CANCELLED", "message": "请求已取消"})
        return self.result(request_id, profile)

    async def _run(self, request_id, profile, deadline):
        started = time.monotonic()
        usage = []
        quality_checks = []
        rules = {"calculation_status": "not_started"}
        try:
            async with asyncio.timeout(max(0, deadline - time.time())):
                op = self.store.operation(request_id, profile)
                cast = self.store.cast(op["cast_id"], profile)
                facts = cast["facts"]
                pack = Knowledge.frozen(self.settings.data_home, facts["versions"]["knowledge"])
                knowledge = pack.retrieve(facts)
                waite = pack.deck_profile == "rws-gd-v1"
                context = {"facts": public_facts(facts),
                           "knowledge": reading_knowledge(knowledge) if waite else knowledge}
                kind, payload = op["kind"], op["input"]
                while kind == "retry":
                    kind, payload = payload["original_kind"], payload["original_input"]
                selected = resolve_policy(payload.get("_generation_policy"))
                if (
                    pack.deck_profile == "thoth-v1"
                    and selected.get("method_profile") != pack.pack["method_profile"]
                ):
                    raise DomainError("REPORT_POLICY_UNSUPPORTED", "透特知识与冻结解读方法不一致", 409)
                if pack.deck_profile != "thoth-v1" and selected.get("method_profile") == "thoth-symbolic-v1":
                    raise DomainError("REPORT_POLICY_UNSUPPORTED", "不能用透特方法解读其他体系牌阵", 409)
                context["generation_policy"] = selected
                try:
                    combinations = analyze_combinations(facts, knowledge)
                    if combinations:
                        context["card_combinations"] = combinations
                    if selected["report_version"] == "2.0":
                        context["analysis_features"] = analyze(facts, knowledge, selected["features_version"])
                    if pack.deck_profile == "rws-gd-v1":
                        features = context.get("analysis_features")
                        elements = (element_result(features["element_relation_scope"], features["element_centers"])
                                    if features else analyze_elements(facts, knowledge))
                        context["element_analysis"] = elements
                        if combinations:
                            context["orientation_analysis"] = analyze_orientation(facts, combinations, elements)
                        if "quality_method" in knowledge:
                            knowledge["quality_method"] = {**knowledge["quality_method"],
                                                           "dignities": elements["scope"]["reason"]}
                except Exception as exc:
                    rules.update({k: context[k] for k in RULE_FIELDS if k in context})
                    rules["calculation_status"] = "partial" if len(rules) > 1 else "failed"
                    raise DomainError("RULE_CALCULATION_FAILED", "规则计算未完成，原牌阵保留", 500) from exc
                rules.update({k: context[k] for k in RULE_FIELDS if k in context})
                rules["calculation_status"] = "succeeded"
                try:
                    saved = self.store.save_rule_metadata(request_id, op["attempt_id"], rules)
                except sqlite3.Error as exc:
                    raise DomainError("STORAGE_UNAVAILABLE", "规则结果写入失败，未调用模型", 503) from exc
                if not saved:
                    raise DomainError("RULE_SNAPSHOT_CONFLICT", "解读状态已变更，未调用模型", 409)
                # Store.finish merges the committed snapshot into every terminal result.
                rules = {}
                if kind == "followup":
                    context["followup"] = payload["question"]
                    reports = [
                        a
                        for a in cast["attempts"]
                        if a["state"] == "succeeded" and a["created"] <= op["created"]
                    ]
                    if payload.get("interpretation_id"):
                        reports = [a for a in reports if a["id"] == payload["interpretation_id"]]
                    context["previous_reports"] = []
                    for previous in reports[-2:]:
                        record = previous_report(previous, pack.deck_profile)
                        if waite:
                            try:
                                validate_directions(record["report"], facts)
                                validate_element_adjacency(record["report"], facts, context["element_analysis"])
                            except (DirectionMismatch, ElementAdjacencyError):
                                # Do not seed the next generation with a rejected historical claim.
                                continue
                        context["previous_reports"].append(record)
                repair, usage = None, []
                for index in range(2):
                    try:
                        raw, metadata = await self.model.generate(context, repair)
                        usage.append(metadata)
                        report = validate_report(
                            raw,
                            facts,
                            knowledge,
                            version=selected["report_version"],
                            followup=kind == "followup",
                            guard_version=selected.get("guard_version"),
                            schema_version=selected.get("schema_version"),
                            followup_statement=context.get("followup"),
                            quality_checks=quality_checks,
                            element_analysis=context.get("element_analysis"),
                        )
                        # Validate the generated body on the immutable spread, before
                        # rendering the user question or marking this attempt successful.
                        if pack.deck_profile == "rws-gd-v1":
                            validate_trend(report, facts["reading"].get("time_range"))
                        break
                    except (ValueError, TypeError) as exc:
                        if isinstance(exc, ModelOutputError):
                            usage.append(exc.metadata)
                        failure = ({"code": "INVALID_TREND"} if isinstance(exc, TrendViolation)
                                   else safe_output_failure(exc))
                        if usage:
                            usage[-1]["validation_failure"] = failure
                        if index or deadline - time.time() < 10:
                            if isinstance(exc, DirectionMismatch):
                                raise DomainError(
                                    "INVALID_CARD_DIRECTION", "牌义方向校验未通过，已保留原牌阵，请重试解读", 502
                                ) from exc
                            if isinstance(exc, ElementAdjacencyError):
                                raise DomainError(
                                    "INVALID_ELEMENT_ADJACENCY", "元素邻位解读未通过校验，已保留原牌阵，请勿重新抽牌", 502
                                ) from exc
                            if isinstance(exc, TrendViolation):
                                raise DomainError(
                                    "INVALID_TREND", "趋势解读未通过校验，已保留原牌阵，请勿重新抽牌", 502
                                ) from exc
                            raise DomainError(
                                "INVALID_MODEL_OUTPUT", "模型报告校验失败；原牌阵保留", 502
                            ) from exc
                        # Send schema paths and error types without echoing rejected model text.
                        if "fields" in failure:
                            repair = json.dumps(failure["fields"][:8], ensure_ascii=False)
                        elif isinstance(exc, DirectionMismatch) and exc.detailed:
                            repair = "；".join(
                                f"{json.dumps(safe_output_failure(err)['path'])} {err}"
                                for err in (exc, *exc.related)
                            )
                        elif "path" in failure:
                            repair = f"{failure['code']} {json.dumps(failure['path'])} {exc}"
                        elif failure["code"] == "REPORT_VALIDATION_FAILED":
                            repair = "核对原牌序、逐牌事实、引用白名单和报告结构，不改变牌阵。"
                        else:
                            repair = str(exc)[:1000]
                metadata = {
                    "calls": usage,
                    "duration_seconds": round(time.monotonic() - started, 3),
                    "generation_policy": selected,
                }
                if quality_checks:
                    metadata["report_quality_checks"] = quality_checks
                    metadata["report_quality"] = quality_checks[-1]
                reference = payload.get("interpretation_id") if kind == "followup" else None
                if kind == "followup":
                    metadata["followup"] = {
                        "question": context["followup"],
                        "reference_id": reference,
                        "cast_id": facts["cast_id"],
                    }
                if selected["report_version"] == "2.0":
                    markdown = render(
                        facts,
                        report,
                        pack.sources.values(),
                        features=context["analysis_features"],
                        followup_question=context.get("followup"),
                        reference_id=reference,
                        renderer_version=selected["renderer_version"],
                    )
                    metadata.update(snapshot_metadata(facts, report, markdown, selected["renderer_version"]))
                self._finish(request_id, "succeeded", report=report, metadata=metadata)
        except TimeoutError:
            self._finish(
                request_id,
                "timed_out",
                error={"code": "DEADLINE_EXCEEDED", "message": "解读超时，原牌阵保留"},
                metadata={
                    **rules,
                    "calls": usage,
                    "duration_seconds": round(time.monotonic() - started, 3),
                    "report_quality_checks": quality_checks,
                },
            )
        except asyncio.CancelledError:
            self._finish(
                request_id,
                "cancelled",
                error={"code": "CANCELLED", "message": "解读已取消，原牌阵保留"},
                metadata={
                    **rules,
                    "calls": usage,
                    "duration_seconds": round(time.monotonic() - started, 3),
                    "report_quality_checks": quality_checks,
                },
            )
        except DomainError as exc:
            self._finish(
                request_id,
                "failed",
                error={"code": exc.code, "message": exc.message},
                metadata={
                    **rules,
                    "calls": usage,
                    "duration_seconds": round(time.monotonic() - started, 3),
                    "report_quality_checks": quality_checks,
                },
            )
        except Exception:
            # Never serialize provider exceptions: their messages can contain request/private data.
            self._finish(
                request_id,
                "failed",
                error={"code": "MODEL_OR_STORAGE_ERROR", "message": "解读调用失败，请查询原牌阵并重试"},
                metadata={
                    **rules,
                    "calls": usage,
                    "duration_seconds": round(time.monotonic() - started, 3),
                    "report_quality_checks": quality_checks,
                },
            )
        finally:
            self.tasks.pop(request_id, None)

    async def cancel(self, request_id, profile):
        self.operation(request_id, profile)
        task = self.tasks.get(request_id)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            # A task cancelled before its first step never enters _run's finally block.
            self.tasks.pop(request_id, None)
        self._finish(request_id, "cancelled", error={"code": "CANCELLED", "message": "请求已取消"})
        return self.result(request_id, profile)

    async def close(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks.clear()
        for request_id, (state, payload) in list(self.pending_finishes.items()):
            self._finish(request_id, state, **payload)
        await self.model.close()
