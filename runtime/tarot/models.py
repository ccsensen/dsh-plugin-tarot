from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationInfo, model_serializer, model_validator

from .input_rules import incomplete_question, normalized, placeholder_option


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Host(StrictModel):
    profile_id: str = Field(min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=256)
    source_event_id: str = Field(min_length=1, max_length=128)
    call_id: str = Field(min_length=1, max_length=256)


class ObservationWindow(StrictModel):
    start_date: str
    end_date: str
    days: StrictInt = Field(gt=0)
    months: StrictInt | None = Field(default=None, gt=0)
    timezone: Literal["Asia/Shanghai"]
    source: Literal["user_specified", "structured_input"] | None = None

    @model_validator(mode="after")
    def inclusive_dates(self):
        start, end = date.fromisoformat(self.start_date), date.fromisoformat(self.end_date)
        if (start.isoformat() != self.start_date or end.isoformat() != self.end_date
                or (end - start).days + 1 != self.days):
            raise ValueError("观察范围与含首尾天数不一致")
        return self


class ReadingInput(StrictModel):
    deck_profile: Literal["rws-gd-v1", "thoth-v1"] = "rws-gd-v1"
    question: str = Field(min_length=2, max_length=4000)
    context: str = Field(default="", max_length=8000)
    time_range: ObservationWindow | None = None
    template_id: Literal[
        "situation_obstacle_advice",
        "past_present_future",
        "relationship_7",
        "decision_ab_5",
        "celtic_10",
        "sephiroth_10",
        "thoth_celtic_10",
        "thoth_fifteen_15",
    ]
    scene: Literal["career", "relationship", "cooperation", "action", "reflection", "short_term"] = (
        "reflection"
    )
    orientation_policy: Literal["mixed_50_50", "upright_only"] = "mixed_50_50"
    option_a: str = Field(default="", max_length=1000)
    option_b: str = Field(default="", max_length=1000)
    parent_cast_id: str | None = Field(default=None, max_length=64)
    recast_reason: str = Field(default="", max_length=1000)
    significator_card_id: str | None = Field(default=None, min_length=1, max_length=100)

    @model_serializer(mode="wrap")
    def preserve_rws_serialization(self, handler):
        value = handler(self)
        if self.time_range is None:
            value.pop("time_range", None)
        if self.significator_card_id is None:
            value.pop("significator_card_id", None)
        # Frozen RWS case hashes and business keys predate the optional profile field.
        if self.deck_profile == "rws-gd-v1":
            value.pop("deck_profile", None)
        return value

    @model_validator(mode="after")
    def coherent(self, info: ValidationInfo):
        if self.significator_card_id and (
            self.deck_profile != "thoth-v1" or self.template_id != "thoth_fifteen_15"
        ):
            raise ValueError("预选代表牌仅适用于透特十五牌阵")
        if self.deck_profile == "thoth-v1":
            if "orientation_policy" not in self.model_fields_set:
                self.orientation_policy = "upright_only"
            elif self.orientation_policy != "upright_only":
                raise ValueError("当前透特方法采用仅正位；受阻表现与逆位分开，不支持独立逆位")
        elif self.template_id.startswith("thoth_"):
            raise ValueError("透特专属牌阵需要 deck_profile=thoth-v1")
        self.question = self.question.strip()
        if len(self.question) < 2:
            raise ValueError("问题不能为空")
        if incomplete_question(self.question):
            raise ValueError("请补充实际咨询问题；只指定牌数或牌阵不能起牌")
        # Legacy auto-selection may keep a non-comparison spread. Its original
        # A/B inputs must still be a valid pair and remain in facts.reading.
        if self.template_id == "decision_ab_5" or (info.context or {}).get("advisory_options"):
            if (
                not self.option_a.strip()
                or not self.option_b.strip()
                or normalized(self.option_a) == normalized(self.option_b)
                or placeholder_option(self.option_a)
                or placeholder_option(self.option_b)
            ):
                raise ValueError("选择比较阵需要两个不同的明确选项")
        elif self.option_a or self.option_b:
            raise ValueError("A/B选项只用于选择比较阵")
        if bool(self.parent_cast_id) != bool(self.recast_reason.strip()):
            raise ValueError("重新起牌需要原cast_id与明确原因")
        return self


class PrepareInput(StrictModel):
    host: Host
    reading: ReadingInput
    remaining_ms: int = Field(default=120000, gt=0, le=120000)


class ExecuteInput(StrictModel):
    profile_id: str = Field(min_length=1, max_length=128)
    remaining_ms: int = Field(default=120000, gt=0, le=120000)


class FollowupInput(StrictModel):
    host: Host
    question: str = Field(min_length=2, max_length=4000)
    interpretation_id: str | None = Field(default=None, max_length=64)
    remaining_ms: int = Field(default=120000, gt=0, le=120000)


class RetryInput(StrictModel):
    host: Host
    attempt_id: str = Field(min_length=1, max_length=64)
    remaining_ms: int = Field(default=120000, gt=0, le=120000)


class Claim(StrictModel):
    text: str = Field(min_length=1, max_length=1600)
    card_ids: list[str] = Field(min_length=1, max_length=10)
    source_refs: list[str] = Field(min_length=1, max_length=15)


class CardInterpretation(Claim):
    card_id: str
    position: int = Field(ge=1, le=10)
    orientation: Literal["upright", "reversed"]
    correspondence: dict


class Report(StrictModel):
    summary: str = Field(min_length=1, max_length=1800)
    per_card: list[CardInterpretation] = Field(min_length=1, max_length=10)
    combinations: list[Claim] = Field(min_length=1, max_length=10)
    tree_relations: list[Claim] = Field(min_length=1, max_length=10)
    conclusions: list[Claim] = Field(min_length=1, max_length=6)
    actions: list[Claim] = Field(min_length=1, max_length=6)
    limitations: list[str] = Field(min_length=1, max_length=8)


class Evidence(StrictModel):
    card_ids: list[str] = Field(min_length=1, max_length=10)
    source_refs: list[str] = Field(min_length=1, max_length=15)


class EvidenceClaim(Evidence):
    text: str = Field(min_length=1, max_length=1200)


class V2CardInterpretation(Evidence):
    card_id: str
    position: int = Field(ge=1, le=10)
    orientation: Literal["upright", "reversed"]
    correspondence: dict
    meaning: str = Field(min_length=1, max_length=350)
    position_effect: str = Field(min_length=1, max_length=350)
    application: str = Field(min_length=1, max_length=500)
    observation: str = Field(min_length=1, max_length=350)


class ActionClaim(EvidenceClaim):
    rationale: str = Field(min_length=1, max_length=350)
    completion_check: str = Field(min_length=1, max_length=350)


class KabbalahAnalysis(StrictModel):
    status: Literal["supported", "limited", "not_applicable"]
    explanation: str = Field(min_length=1, max_length=600)
    claims: list[EvidenceClaim] = Field(max_length=3)

    @model_validator(mode="after")
    def coherent(self):
        if self.status == "supported" and not self.claims:
            raise ValueError("supported需要有依据的卡巴拉解释")
        if self.status == "not_applicable" and self.claims:
            raise ValueError("not_applicable不能携带卡巴拉结论")
        return self


class InitialReportV2(StrictModel):
    report_version: Literal["2.0"]
    kind: Literal["initial"]
    direct_answer: EvidenceClaim
    overview: EvidenceClaim
    per_card: list[V2CardInterpretation] = Field(min_length=1, max_length=10)
    synthesis: list[EvidenceClaim] = Field(min_length=1, max_length=3)
    kabbalah: KabbalahAnalysis
    blind_spots: list[EvidenceClaim] = Field(max_length=3)
    conditions: list[EvidenceClaim] = Field(min_length=1, max_length=3)
    actions: list[ActionClaim] = Field(min_length=3, max_length=3)
    closing: EvidenceClaim
    limitations: list[str] = Field(min_length=1, max_length=4)


class FollowupReportV2(StrictModel):
    report_version: Literal["2.0"]
    kind: Literal["followup"]
    direct_answer: EvidenceClaim
    per_card: list[V2CardInterpretation] = Field(min_length=1, max_length=10)
    relation_to_previous: EvidenceClaim
    actions: list[ActionClaim] = Field(min_length=1, max_length=3)
    conditions: list[EvidenceClaim] = Field(min_length=1, max_length=3)
    limitations: list[str] = Field(min_length=1, max_length=4)


class ThothEvidenceClaim(EvidenceClaim):
    card_ids: list[str] = Field(min_length=1, max_length=15)


class ThothCardInterpretation(V2CardInterpretation):
    card_ids: list[str] = Field(min_length=1, max_length=15)
    position: int = Field(ge=1, le=15)


class ThothActionClaim(ActionClaim):
    card_ids: list[str] = Field(min_length=1, max_length=15)


class ThothKabbalahAnalysis(KabbalahAnalysis):
    claims: list[ThothEvidenceClaim] = Field(max_length=3)


class ThothInitialReportV2(InitialReportV2):
    """Independent fifteen-card capacity; historical RWS schemas stay unchanged."""

    direct_answer: ThothEvidenceClaim
    overview: ThothEvidenceClaim
    per_card: list[ThothCardInterpretation] = Field(min_length=1, max_length=15)
    synthesis: list[ThothEvidenceClaim] = Field(min_length=1, max_length=3)
    kabbalah: ThothKabbalahAnalysis
    blind_spots: list[ThothEvidenceClaim] = Field(max_length=3)
    conditions: list[ThothEvidenceClaim] = Field(min_length=1, max_length=3)
    actions: list[ThothActionClaim] = Field(min_length=3, max_length=3)
    closing: ThothEvidenceClaim


class ThothFollowupReportV2(FollowupReportV2):
    direct_answer: ThothEvidenceClaim
    per_card: list[ThothCardInterpretation] = Field(min_length=1, max_length=15)
    relation_to_previous: ThothEvidenceClaim
    actions: list[ThothActionClaim] = Field(min_length=1, max_length=3)
    conditions: list[ThothEvidenceClaim] = Field(min_length=1, max_length=3)


class DrawnCard(StrictModel):
    card_id: str
    name: str
    name_en: str
    position: int = Field(ge=1, le=15)
    position_name: str
    orientation: Literal["upright", "reversed"]
    correspondence: dict
    display: dict[str, str] | None = None


class CastFacts(StrictModel):
    cast_id: str
    created_at: str
    reading: ReadingInput
    spread: dict
    cards: list[DrawnCard]
    versions: dict[str, str]
    random_method: str


class ReadingResponse(StrictModel):
    schema_version: Literal["1.0"]
    status: Literal["prepared", "running", "succeeded", "failed", "timed_out", "cancelled", "interrupted"]
    request_id: str
    cast_id: str | None
    interpretation_id: str | None
    facts: CastFacts | None
    report: Report | InitialReportV2 | FollowupReportV2 | ThothInitialReportV2 | ThothFollowupReportV2 | None
    report_markdown: str | None
    metadata: dict | None
    error: dict | None
    recovery: dict | None
    attempts: list[dict] | None = None
