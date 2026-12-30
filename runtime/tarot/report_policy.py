"""Pinned generation contracts: existing prepared operations default to V1."""

from .errors import DomainError
from .models import (
    FollowupReportV2,
    InitialReportV2,
    Report,
    ThothFollowupReportV2,
    ThothInitialReportV2,
)

POLICIES = {
    "1.0": {"report_version": "1.0", "prompt_version": "gd-rws-report-1", "renderer_version": "1.0"},
    "2.0": {
        "report_version": "2.0",
        "prompt_version": "gd-rws-report-2.1",
        "renderer_version": "2.0",
        "features_version": "gd-rws-features-1",
    },
}
LEGACY_V2_POLICY = {**POLICIES["2.0"], "prompt_version": "gd-rws-report-2"}
QUALITY_POLICY = {
    "report_version": "2.0",
    "prompt_version": "gd-rws-report-2.2",
    "renderer_version": "2.1",
    "features_version": "gd-rws-features-2",
}
THOTH_POLICY = {
    "report_version": "2.0",
    "prompt_version": "thoth-report-1",
    "renderer_version": "2.1",
    "features_version": "thoth-features-1",
    "guard_version": "tarot-report-guard-1",
    "schema_version": "fixed-card-schema-1",
    "method_profile": "thoth-symbolic-v1",
}
STRATEGIES = {
    "v1": POLICIES["1.0"],
    "v2-original": LEGACY_V2_POLICY,
    "v2-baseline": POLICIES["2.0"],
    "quality-20260920": QUALITY_POLICY,
    "quality-20260920-r2": {**QUALITY_POLICY, "prompt_version": "gd-rws-report-2.3"},
    "quality-20260920-r3": {**QUALITY_POLICY, "prompt_version": "gd-rws-report-2.4"},
    "quality-20260923": {**QUALITY_POLICY, "prompt_version": "gd-rws-report-2.5"},
    "quality-20260923-r2": {**QUALITY_POLICY, "prompt_version": "gd-rws-report-2.6"},
    "quality-20261009": {
        **QUALITY_POLICY,
        "prompt_version": "gd-rws-report-2.7",
        "guard_version": "tarot-report-guard-1",
    },
    "quality-20261009-r2": {
        **QUALITY_POLICY,
        "prompt_version": "gd-rws-report-2.8",
        "guard_version": "tarot-report-guard-1",
        "schema_version": "fixed-card-schema-1",
    },
    "thoth-symbolic-v1": THOTH_POLICY,
    "thoth-symbolic-v2": {**THOTH_POLICY, "guard_version": "tarot-report-guard-2"},
    "thoth-symbolic-v3": {
        **THOTH_POLICY,
        "guard_version": "tarot-report-guard-2",
        "prompt_version": "thoth-report-2",
        "reasoning_effort": "low",
        "max_output_tokens": 14000,
    },
    "thoth-symbolic-v4": {
        **THOTH_POLICY,
        "guard_version": "tarot-report-guard-2",
        "schema_version": "fixed-card-schema-2",
        "prompt_version": "thoth-report-2",
        "reasoning_effort": "low",
        "max_output_tokens": 14000,
    },
}
STRATEGIES["quality-20261012"] = {
    **STRATEGIES["quality-20261009-r2"],
    "guard_version": "tarot-report-guard-2",
}
STRATEGIES["quality-20261012-r2"] = {
    **STRATEGIES["quality-20261012"],
    "prompt_version": "gd-rws-report-2.9",
    "schema_version": "fixed-card-schema-2",
}
STRATEGIES["quality-20261012-r3"] = {
    **STRATEGIES["quality-20261012-r2"],
    "reasoning_effort": "low",
    "max_output_tokens": 14000,
}
STRATEGIES["thoth-symbolic-v5"] = {
    **STRATEGIES["thoth-symbolic-v4"],
    "prompt_version": "thoth-report-3",
    "features_version": "thoth-features-2",
    "renderer_version": "2.2",
}


def policy(version, strategy=None):
    selected = POLICIES[version] if strategy is None else STRATEGIES.get(strategy)
    if selected is None or selected["report_version"] != version:
        raise DomainError("REPORT_POLICY_UNSUPPORTED", "报告版本与策略不兼容", 409)
    return dict(selected)


def resolve_policy(value):
    value = value if value is not None else policy("1.0")
    if not isinstance(value, dict) or (value not in STRATEGIES.values()):
        raise DomainError("REPORT_POLICY_UNSUPPORTED", "原报告策略版本不可用，不能自动换版", 409)
    return dict(value)


def report_model(version, followup=False, deck_profile="rws-gd-v1"):
    if deck_profile not in {"rws-gd-v1", "thoth-v1"}:
        raise ValueError("不支持的牌组体系")
    if deck_profile == "thoth-v1":
        if version != "2.0":
            raise ValueError("透特牌组仅支持V2报告")
        return ThothFollowupReportV2 if followup else ThothInitialReportV2
    if version == "1.0":
        return Report
    if version == "2.0":
        return FollowupReportV2 if followup else InitialReportV2
    raise ValueError("不支持的报告版本")


def previous_report(attempt, deck_profile="rws-gd-v1"):
    report = attempt["report"]
    version = report.get("report_version", "1.0")
    cls = report_model(version, report.get("kind") == "followup", deck_profile)
    normalized = cls.model_validate(report).model_dump()
    return {"id": attempt["id"], "report_version": version, "report": normalized}
