#!/usr/bin/env python3
"""Validate Ziroom pipeline artifacts, apply hard constraints, and rank candidates."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


CONFIDENCE_SCORES = {
    "high": 100.0,
    "medium": 70.0,
    "low": 40.0,
    "unavailable": 0.0,
}
DEFAULT_WEIGHTS = {
    "commute": 40.0,
    "cost": 30.0,
    "fit": 20.0,
    "confidence": 10.0,
}
NORMAL_STATUSES = {"ready", "no_verified_match", "no_eligible_listings"}
VALID_URL = re.compile(r"https://[^/]+\.ziroom\.com/x/(\d+)\.html")
FEATURE_ALIASES = {
    "近地铁": "near_metro",
    "near_metro": "near_metro",
    "有电梯": "elevator",
    "elevator": "elevator",
}


def load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"JSON 顶层必须是对象：{path}")
    return data


def as_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return float(value)
    return None


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def is_unknown(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in {"", "页面未显示", "未知", "待确认", "null", "none"}
    return False


def normalized_weights(raw: Any) -> dict[str, float]:
    source = raw if isinstance(raw, dict) else {}
    values: dict[str, float] = {}
    for key, default in DEFAULT_WEIGHTS.items():
        value = as_number(source.get(key))
        values[key] = value if value is not None and value >= 0 else default
    total = sum(values.values())
    if total <= 0:
        values = DEFAULT_WEIGHTS.copy()
        total = sum(values.values())
    return {key: round(value * 100.0 / total, 6) for key, value in values.items()}


def budget_metric(
    requirements: dict[str, Any], cost: dict[str, Any]
) -> tuple[float | None, float | None, str]:
    budget = requirements.get("budget") if isinstance(requirements.get("budget"), dict) else {}
    maximum_total = as_number(budget.get("max_monthly_total"))
    if maximum_total is not None:
        return as_number(cost.get("monthly_total")), maximum_total, "月度租金及服务费"
    return as_number(cost.get("rent")), as_number(budget.get("max_rent")), "页面月租"


def descending_budget_score(actual: float | None, maximum: float | None) -> tuple[float, list[str]]:
    if actual is None or maximum is None or maximum <= 0:
        return 55.0, ["成本或预算基准不完整，成本分使用中性偏低值"]
    ratio = actual / maximum
    if ratio <= 0.5:
        return 100.0, []
    score = 100.0 - ((ratio - 0.5) / 0.5) * 40.0
    return round(max(40.0, min(100.0, score)), 2), []


def commute_score(minutes: float | None, maximum: float | None, status: str) -> tuple[float, list[str]]:
    if minutes is None:
        return 40.0, ["缺少可用通勤时长，通勤分使用低参考值"]
    if maximum is not None and maximum > 0:
        ratio = minutes / maximum
        if ratio <= 0.5:
            score = 100.0
        else:
            score = max(20.0, 100.0 - ((ratio - 0.5) / 0.5) * 40.0)
    elif minutes <= 30:
        score = 100.0
    elif minutes <= 45:
        score = 85.0
    elif minutes <= 60:
        score = 70.0
    elif minutes <= 90:
        score = 45.0
    else:
        score = 20.0
    warnings = []
    if status == "low_confidence":
        warnings.append("通勤时长可用但可信度较低")
    return round(score, 2), warnings


def feature_key(value: Any) -> str:
    text = str(value).strip()
    return FEATURE_ALIASES.get(text, text)


def feature_status(record: dict[str, Any], key: str) -> str:
    features = record.get("features") if isinstance(record.get("features"), dict) else {}
    evidence = features.get(key)
    if isinstance(evidence, dict):
        status = str(evidence.get("status", "unverified"))
        if status in {"confirmed", "violated", "unverified", "not_applicable"}:
            return status
    return "unverified"


def exact_direction_match(actual: Any, required: list[Any]) -> bool:
    actual_text = str(actual).strip()
    return any(actual_text == str(item).strip() for item in required if str(item).strip())


def elevator_state(value: Any) -> str:
    if is_unknown(value):
        return "unknown"
    text = str(value)
    if "无" in text or "没有" in text:
        return "absent"
    if "有" in text:
        return "present"
    return "unknown"


def knowledge_requirements(requirements: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in as_list(requirements.get("knowledge_requirements")) if isinstance(item, dict)]


def knowledge_evaluation_map(knowledge: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not isinstance(knowledge, dict):
        return {}
    return {
        str(item.get("requirement_id")): item
        for item in as_list(knowledge.get("evaluations"))
        if isinstance(item, dict) and item.get("requirement_id") is not None
    }


def knowledge_fit_score(
    requirements: dict[str, Any], knowledge: dict[str, Any] | None
) -> tuple[float | None, list[str], dict[str, Any]]:
    requested = knowledge_requirements(requirements)
    if not requested:
        return None, [], {"required": False, "coverage": None, "status": "not_required"}

    evaluations = knowledge_evaluation_map(knowledge)
    weighted_sum = 0.0
    total_weight = 0.0
    covered = 0
    warnings: list[str] = []
    allowed_scores = {
        "supported": 100.0,
        "contradicted": 0.0,
        "insufficient_evidence": 50.0,
    }

    for requirement in requested:
        requirement_id = str(requirement.get("requirement_id", "")).strip()
        if not requirement_id:
            continue
        weight = as_number(requirement.get("weight"))
        weight = weight if weight is not None and weight > 0 else 1.0
        evaluation = evaluations.get(requirement_id)
        if evaluation is None:
            status = "insufficient_evidence"
            warnings.append(f"缺少知识需求评估：{requirement_id}")
        else:
            status = str(evaluation.get("status", "insufficient_evidence"))
        if status == "not_applicable":
            continue
        score = allowed_scores.get(status, 50.0)
        if status in {"supported", "contradicted"}:
            covered += 1
        elif status not in allowed_scores:
            warnings.append(f"知识需求状态无效，按证据不足处理：{requirement_id}")
        weighted_sum += score * weight
        total_weight += weight

    if total_weight <= 0:
        score = 50.0
        warnings.append("没有可参与评分的知识需求证据")
    else:
        score = round(weighted_sum / total_weight, 2)
    coverage = round(covered / len(requested), 4) if requested else None
    status = str(knowledge.get("status", "missing")) if isinstance(knowledge, dict) else "missing"
    if status != "ready":
        warnings.append(f"知识评估状态为 {status}，未取得的条件按证据不足处理")
    return score, list(dict.fromkeys(warnings)), {
        "required": True,
        "coverage": coverage,
        "status": status,
    }


def hard_knowledge_evidence(
    requirements: dict[str, Any], knowledge: dict[str, Any] | None
) -> tuple[list[str], list[str]]:
    violations: list[str] = []
    unverified: list[str] = []
    evaluations = knowledge_evaluation_map(knowledge)
    for requirement in knowledge_requirements(requirements):
        if requirement.get("hard") is not True:
            continue
        requirement_id = str(requirement.get("requirement_id", "")).strip()
        label = requirement.get("raw_text") or requirement_id or "未命名知识条件"
        evaluation = evaluations.get(requirement_id)
        if evaluation is None:
            unverified.append(f"硬性知识条件缺少评估：{label}")
            continue
        status = str(evaluation.get("status", "insufficient_evidence"))
        confidence = str(evaluation.get("confidence", "unavailable")).lower()
        authoritative = evaluation.get("authoritative") is True
        if status == "supported" and confidence in {"high", "medium"}:
            continue
        if status == "contradicted" and confidence == "high" and authoritative:
            violations.append(f"权威知识证据明确不满足：{label}")
        else:
            unverified.append(f"硬性知识条件未充分验证：{label}")
    return violations, unverified


def hard_constraint_evidence(
    requirements: dict[str, Any],
    record: dict[str, Any],
    knowledge: dict[str, Any] | None,
    global_unverified: list[str],
) -> tuple[list[str], list[str], list[str]]:
    violations: list[str] = []
    unverified: list[str] = list(global_unverified)
    warnings: list[str] = []
    listing = record.get("listing") if isinstance(record.get("listing"), dict) else {}
    cost = record.get("cost") if isinstance(record.get("cost"), dict) else {}
    commute = record.get("commute") if isinstance(record.get("commute"), dict) else {}
    hard = requirements.get("hard_constraints") if isinstance(requirements.get("hard_constraints"), dict) else {}

    record_status = str(record.get("status", "invalid"))
    if record_status in {"dependency_blocked", "detail_error", "invalid_input", "failed"}:
        violations.append(f"房源记录不可用于评分：{record_status}")

    url = listing.get("url")
    if not isinstance(url, str) or VALID_URL.fullmatch(url) is None:
        violations.append("缺少有效的自如详情页 URL")

    actual_cost, maximum_cost, cost_label = budget_metric(requirements, cost)
    if maximum_cost is not None:
        if actual_cost is None:
            unverified.append(f"无法确认{cost_label}是否满足预算")
        elif actual_cost > maximum_cost:
            violations.append(f"{cost_label}{actual_cost:g}元超过上限{maximum_cost:g}元")

    required_mode = hard.get("rental_mode")
    actual_mode = listing.get("rental_mode")
    if required_mode:
        if is_unknown(actual_mode):
            unverified.append("无法确认租住方式")
        elif str(actual_mode).strip() != str(required_mode).strip():
            violations.append(f"租住方式为{actual_mode}，不满足{required_mode}")

    directions = as_list(hard.get("required_directions"))
    if directions:
        actual_direction = listing.get("direction")
        if is_unknown(actual_direction):
            unverified.append("无法确认硬性朝向")
        elif not exact_direction_match(actual_direction, directions):
            violations.append(f"朝向为{actual_direction}，不满足硬性朝向要求")

    lease_terms = as_list(hard.get("required_lease_terms"))
    if lease_terms:
        actual_lease = listing.get("lease")
        if is_unknown(actual_lease):
            unverified.append("无法从详情确认硬性租期")
        elif not exact_direction_match(actual_lease, lease_terms):
            violations.append(f"签约时长为{actual_lease}，不满足硬性租期要求")

    if hard.get("elevator_required"):
        state = elevator_state(listing.get("elevator"))
        if state == "absent":
            violations.append("页面明确显示无电梯")
        elif state == "unknown":
            unverified.append("无法确认是否有电梯")

    required_features = as_list(hard.get("required_features"))
    for raw_feature in required_features:
        key = feature_key(raw_feature)
        if key == "elevator":
            continue
        status = feature_status(record, key)
        if status == "violated":
            violations.append(f"硬性特征不满足：{raw_feature}")
        elif status != "confirmed":
            unverified.append(f"硬性特征缺少可靠证据：{raw_feature}")

    maximum_commute = as_number(hard.get("max_commute_minutes"))
    if maximum_commute is None:
        commute_req = requirements.get("commute") if isinstance(requirements.get("commute"), dict) else {}
        maximum_commute = as_number(commute_req.get("max_minutes"))
    if maximum_commute is not None:
        commute_status = str(commute.get("status", "unavailable"))
        minutes = as_number(commute.get("duration_minutes"))
        if commute_status == "ready" and minutes is not None:
            if minutes > maximum_commute:
                violations.append(f"通勤{minutes:g}分钟超过上限{maximum_commute:g}分钟")
        elif commute_status == "low_confidence" and minutes is not None:
            unverified.append("通勤时长置信度不足，无法验证硬性上限")
        else:
            unverified.append("缺少可验证的完整通勤路线")

    knowledge_violations, knowledge_unverified = hard_knowledge_evidence(requirements, knowledge)
    violations.extend(knowledge_violations)
    unverified.extend(knowledge_unverified)

    quality = record.get("data_quality") if isinstance(record.get("data_quality"), dict) else {}
    warnings.extend(str(item) for item in as_list(quality.get("warnings")) if str(item).strip())
    warnings.extend(f"缺失字段：{item}" for item in as_list(quality.get("missing_fields")) if str(item).strip())
    return list(dict.fromkeys(violations)), list(dict.fromkeys(unverified)), list(dict.fromkeys(warnings))


def fit_score(requirements: dict[str, Any], record: dict[str, Any]) -> tuple[float, list[str]]:
    preferences = requirements.get("preferences") if isinstance(requirements.get("preferences"), dict) else {}
    listing = record.get("listing") if isinstance(record.get("listing"), dict) else {}
    checks: list[float] = []
    warnings: list[str] = []

    directions = as_list(preferences.get("preferred_directions"))
    if directions:
        actual = listing.get("direction")
        if is_unknown(actual):
            checks.append(40.0)
            warnings.append("页面未显示可确认的偏好朝向")
        else:
            checks.append(100.0 if exact_direction_match(actual, directions) else 0.0)

    if preferences.get("elevator_preferred"):
        state = elevator_state(listing.get("elevator"))
        checks.append(100.0 if state == "present" else 40.0 if state == "unknown" else 0.0)
        if state == "unknown":
            warnings.append("页面未显示可确认的电梯信息")

    for raw_feature in as_list(preferences.get("preferred_features")):
        status = feature_status(record, feature_key(raw_feature))
        checks.append(100.0 if status == "confirmed" else 0.0 if status == "violated" else 40.0)
        if status not in {"confirmed", "violated"}:
            warnings.append(f"无法确认偏好特征：{raw_feature}")

    return (80.0, []) if not checks else (round(sum(checks) / len(checks), 2), warnings)


def confidence_score(
    requirements: dict[str, Any], record: dict[str, Any], knowledge: dict[str, Any] | None
) -> tuple[float, list[str]]:
    quality = record.get("data_quality") if isinstance(record.get("data_quality"), dict) else {}
    levels = [
        quality.get("detail_confidence", "unavailable"),
        quality.get("cost_confidence", "unavailable"),
        quality.get("geocoding_confidence", "unavailable"),
        quality.get("commute_confidence", "unavailable"),
    ]
    if knowledge_requirements(requirements):
        levels.append(
            knowledge.get("overall_confidence", "unavailable")
            if isinstance(knowledge, dict)
            else "unavailable"
        )
    normalized = [str(level).lower() if str(level).lower() in CONFIDENCE_SCORES else "unavailable" for level in levels]
    warnings = ["至少一项数据可信度较低或不可用"] if any(level in {"low", "unavailable"} for level in normalized) else []
    return round(sum(CONFIDENCE_SCORES[level] for level in normalized) / len(normalized), 2), warnings


def identity(record: dict[str, Any], fallback_id: str, fallback_url: str | None) -> dict[str, Any]:
    listing = record.get("listing") if isinstance(record.get("listing"), dict) else {}
    return {
        "listing_id": str(listing.get("listing_id") or fallback_id),
        "title": listing.get("title") or fallback_id,
        "url": listing.get("url") or fallback_url,
    }


def score_record(
    requirements: dict[str, Any],
    record: dict[str, Any],
    knowledge: dict[str, Any] | None,
    fallback_id: str,
    fallback_url: str | None,
    weights: dict[str, float],
    global_unverified: list[str],
) -> tuple[str, dict[str, Any]]:
    base = identity(record, fallback_id, fallback_url)
    cost = record.get("cost") if isinstance(record.get("cost"), dict) else {}
    commute = record.get("commute") if isinstance(record.get("commute"), dict) else {}
    violations, unverified, warnings = hard_constraint_evidence(
        requirements, record, knowledge, global_unverified
    )

    if violations:
        return "excluded", {**base, "reasons": violations, "unverified_reasons": unverified, "warnings": warnings}

    actual_cost, maximum_cost, _ = budget_metric(requirements, cost)
    cost_value, cost_warnings = descending_budget_score(actual_cost, maximum_cost)
    hard = requirements.get("hard_constraints") if isinstance(requirements.get("hard_constraints"), dict) else {}
    maximum_commute = as_number(hard.get("max_commute_minutes"))
    if maximum_commute is None:
        commute_requirement = requirements.get("commute") if isinstance(requirements.get("commute"), dict) else {}
        maximum_commute = as_number(commute_requirement.get("max_minutes"))
    commute_status = str(commute.get("status", "unavailable"))
    minutes = as_number(commute.get("duration_minutes"))
    commute_value, commute_warnings = commute_score(minutes, maximum_commute, commute_status)
    page_fit_value, fit_warnings = fit_score(requirements, record)
    knowledge_value, knowledge_warnings, knowledge_summary = knowledge_fit_score(requirements, knowledge)
    if knowledge_value is None:
        fit_value = page_fit_value
        knowledge_share = 0.0
    else:
        scoring = requirements.get("scoring") if isinstance(requirements.get("scoring"), dict) else {}
        configured_share = as_number(scoring.get("knowledge_fit_share"))
        knowledge_share = configured_share if configured_share is not None else 0.5
        knowledge_share = max(0.0, min(1.0, knowledge_share))
        fit_value = round(
            page_fit_value * (1.0 - knowledge_share) + knowledge_value * knowledge_share,
            2,
        )
    confidence_value, confidence_warnings = confidence_score(requirements, record, knowledge)
    warnings.extend(
        cost_warnings
        + commute_warnings
        + fit_warnings
        + knowledge_warnings
        + confidence_warnings
    )
    warnings = list(dict.fromkeys(warnings))
    total = (
        commute_value * weights["commute"]
        + cost_value * weights["cost"]
        + fit_value * weights["fit"]
        + confidence_value * weights["confidence"]
    ) / 100.0
    result = {
        **base,
        "monthly_total": as_number(cost.get("monthly_total")),
        "rent": as_number(cost.get("rent")),
        "commute_minutes": minutes,
        "commute_status": commute_status,
        "knowledge": {
            **knowledge_summary,
            "score": knowledge_value,
            "fit_share": knowledge_share,
        },
        "scores": {
            "cost": cost_value,
            "commute": commute_value,
            "page_fit": page_fit_value,
            "knowledge_fit": knowledge_value,
            "fit": fit_value,
            "confidence": confidence_value,
            "total": round(total, 2),
        },
        "warnings": warnings,
    }
    if unverified:
        result["unverified_reasons"] = unverified
        return "unverified", result
    return "eligible", result


def sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
    minutes = item.get("commute_minutes")
    cost = item.get("monthly_total")
    return (
        -float(item["scores"]["total"]),
        float(minutes) if minutes is not None else math.inf,
        float(cost) if cost is not None else math.inf,
        str(item.get("listing_id", "")),
    )


def reconcile_search(search: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    issues: list[str] = []
    global_unverified: list[str] = []
    if search.get("status") != "ready":
        issues.append(f"搜索状态不是 ready：{search.get('status')}")
    if search.get("filters_verified") is not True:
        issues.append("搜索筛选未通过最终验证")
    if search.get("session_closed") is not True:
        issues.append("搜索会话未确认关闭")
    for item in as_list(search.get("condition_resolution")):
        if not isinstance(item, dict) or item.get("hard") is not True:
            continue
        status = str(item.get("status", "unknown"))
        if status not in {"retained", "covered"}:
            if item.get("requires_detail_verification") is True:
                continue
            label = item.get("requested") or item.get("requirement_id") or "未知条件"
            global_unverified.append(f"搜索阶段未实际保留硬性条件：{label}（{status}）")
    mismatches = as_list(search.get("filter_mismatches"))
    if mismatches:
        issues.append(f"搜索存在 {len(mismatches)} 个筛选差异")
    return {
        "consistent": not issues,
        "issues": issues,
        "unverified_hard_conditions": global_unverified,
    }, global_unverified


def manifest_entries(
    search: dict[str, Any], manifest: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    expected: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, str]] = []
    for raw in as_list(search.get("items")):
        if not isinstance(raw, dict):
            continue
        listing_id = str(raw.get("listing_id", ""))
        url = raw.get("url")
        match = VALID_URL.fullmatch(url) if isinstance(url, str) else None
        if not listing_id or match is None or match.group(1) != listing_id:
            errors.append({"listing_id": listing_id, "error": "搜索结果 listing_id 与 URL 不一致"})
            continue
        expected[listing_id] = raw

    supplied = {
        str(item.get("listing_id")): item
        for item in as_list(manifest.get("items"))
        if isinstance(item, dict) and item.get("listing_id") is not None
    }
    entries: list[dict[str, Any]] = []
    for listing_id, search_item in expected.items():
        entry = supplied.get(listing_id)
        if entry is None:
            entries.append({**search_item, "status": "missing_manifest_entry", "record_path": None})
            continue
        if entry.get("url") != search_item.get("url"):
            errors.append({"listing_id": listing_id, "error": "记录清单 URL 与搜索结果不一致"})
        entries.append({**search_item, **entry, "listing_id": listing_id, "url": search_item.get("url")})

    extra_ids = sorted(set(supplied) - set(expected))
    for listing_id in extra_ids:
        errors.append({"listing_id": listing_id, "error": "记录清单包含搜索结果之外的房源"})
    return entries, errors


def validate_manifest_artifacts(
    search: dict[str, Any], manifest: dict[str, Any]
) -> None:
    """Fail closed unless every searched listing has a complete accepted record set."""
    entries, errors = manifest_entries(search, manifest)
    if errors:
        raise ValueError("记录清单与搜索结果不一致：" + json.dumps(errors, ensure_ascii=False))
    if not entries:
        raise ValueError("记录清单没有可验收候选")

    for entry in entries:
        listing_id = str(entry.get("listing_id", ""))
        url = entry.get("url")
        record_status = entry.get("record_status")
        if record_status not in {"ready", "partial"}:
            raise ValueError(
                f"房源 {listing_id} 的 record_status={record_status!r} 不可进入评分"
            )

        record_path = entry.get("record_path")
        if not isinstance(record_path, str) or not record_path.startswith("/outputs/"):
            raise ValueError(
                f"房源 {listing_id} 的 record_path 必须位于 /outputs/：{record_path!r}"
            )
        if record_path.startswith(("/tmp/outputs/", "/work/")):
            raise ValueError(f"房源 {listing_id} 使用了禁止的镜像输出路径")

        record_file = Path(record_path)
        record_dir = record_file.parent
        companion_paths = {
            "detail.json": record_dir / "detail.json",
            "detail.md": record_dir / "detail.md",
            "commute.json": record_dir / "commute.json",
            "record.json": record_file,
        }
        missing = [name for name, path in companion_paths.items() if not path.is_file()]
        if missing:
            raise ValueError(f"房源 {listing_id} 缺少完整补全文件：{'、'.join(missing)}")

        detail = load_json(companion_paths["detail.json"])
        load_json(companion_paths["commute.json"])
        record = load_json(record_file)
        if not companion_paths["detail.md"].read_text(encoding="utf-8").strip():
            raise ValueError(f"房源 {listing_id} 的 detail.md 为空")
        if record.get("status") != record_status:
            raise ValueError(f"房源 {listing_id} 的清单状态与 record.json 不一致")
        if record.get("status") not in {"ready", "partial"}:
            raise ValueError(f"房源 {listing_id} 的 record.json 是故障占位文件")

        record_identity = identity(record, listing_id, url)
        if record_identity["listing_id"] != listing_id or record_identity["url"] != url:
            raise ValueError(f"房源 {listing_id} 的 record.json 身份与搜索结果不一致")
        if (
            str(detail.get("listing_id", "")) != listing_id
            or detail.get("url") != url
        ):
            raise ValueError(f"房源 {listing_id} 的 detail.json 身份与搜索结果不一致")


def requirements_summary(requirements: dict[str, Any]) -> dict[str, Any]:
    return {
        "city": requirements.get("city"),
        "budget": requirements.get("budget"),
        "commute": requirements.get("commute"),
        "hard_constraints": requirements.get("hard_constraints"),
        "preferences": requirements.get("preferences"),
        "knowledge_base": requirements.get("knowledge_base"),
        "knowledge_requirements": requirements.get("knowledge_requirements"),
        "scoring": requirements.get("scoring"),
    }


def build_ranking(
    requirements: dict[str, Any], search: dict[str, Any], manifest: dict[str, Any]
) -> dict[str, Any]:
    weights = normalized_weights(requirements.get("weights"))
    reconciliation, global_unverified = reconcile_search(search)
    entries, errors = manifest_entries(search, manifest)
    buckets: dict[str, list[dict[str, Any]]] = {"eligible": [], "unverified": [], "excluded": []}
    knowledge_required = bool(knowledge_requirements(requirements))
    knowledge_evaluated_count = 0
    knowledge_missing_count = 0

    for entry in entries:
        listing_id = str(entry.get("listing_id", ""))
        url = entry.get("url") if isinstance(entry.get("url"), str) else None
        record_path = entry.get("record_path")
        if not isinstance(record_path, str) or not record_path:
            buckets["excluded"].append({
                "listing_id": listing_id,
                "title": entry.get("name") or listing_id,
                "url": url,
                "reasons": [
                    f"房源记录不可用于评分：{entry.get('record_status', entry.get('status', 'missing_record'))}"
                ],
                "warnings": [],
            })
            continue
        try:
            record = load_json(Path(record_path))
            knowledge: dict[str, Any] | None = None
            if knowledge_required:
                knowledge_path = entry.get("knowledge_path")
                if isinstance(knowledge_path, str) and knowledge_path:
                    try:
                        knowledge = load_json(Path(knowledge_path))
                        if (
                            str(knowledge.get("listing_id", "")) != listing_id
                            or knowledge.get("url") != url
                        ):
                            errors.append({
                                "listing_id": listing_id,
                                "error": "知识评估身份与搜索结果不一致",
                            })
                            knowledge = None
                            knowledge_missing_count += 1
                        elif knowledge.get("status") == "ready":
                            knowledge_evaluated_count += 1
                        else:
                            knowledge_missing_count += 1
                    except (OSError, ValueError, json.JSONDecodeError) as exc:
                        errors.append({"listing_id": listing_id, "error": f"知识评估无法读取：{exc}"})
                        knowledge_missing_count += 1
                else:
                    knowledge_missing_count += 1
            bucket, result = score_record(
                requirements, record, knowledge, listing_id, url, weights, global_unverified
            )
            record_identity = identity(record, listing_id, url)
            if record_identity["listing_id"] != listing_id or record_identity["url"] != url:
                buckets["excluded"].append({
                    **record_identity,
                    "reasons": ["房源记录身份与搜索结果不一致"],
                    "warnings": [],
                })
            else:
                buckets[bucket].append(result)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            errors.append({"listing_id": listing_id, "error": str(exc)})
            buckets["excluded"].append({
                "listing_id": listing_id,
                "title": entry.get("name") or listing_id,
                "url": url,
                "reasons": ["房源记录无法读取"],
                "warnings": [str(exc)],
            })

    for bucket_name in ("eligible", "unverified"):
        buckets[bucket_name].sort(key=sort_key)
        for index, item in enumerate(buckets[bucket_name], start=1):
            item["rank"] = index

    if buckets["eligible"]:
        status = "ready"
    elif buckets["unverified"]:
        status = "no_verified_match"
    else:
        status = "no_eligible_listings"

    reason_counts = Counter(
        reason
        for item in buckets["excluded"]
        for reason in as_list(item.get("reasons"))
    )
    common_reasons = [
        {"reason": reason, "count": count}
        for reason, count in reason_counts.most_common()
    ]

    return {
        "schema_version": "1.1",
        "status": status,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "requirements_summary": requirements_summary(requirements),
        "weights": weights,
        "record_count": len(entries),
        "eligible_count": len(buckets["eligible"]),
        "unverified_count": len(buckets["unverified"]),
        "excluded_count": len(buckets["excluded"]),
        **buckets,
        "search_reconciliation": reconciliation,
        "knowledge_summary": {
            "required": knowledge_required,
            "evaluated_count": knowledge_evaluated_count,
            "missing_count": knowledge_missing_count,
        },
        "common_exclusion_reasons": common_reasons,
        "errors": errors,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="校验自如租房流水线产物并确定性评分")
    parser.add_argument("--requirements", required=True, type=Path)
    parser.add_argument("--search-results", required=True, type=Path)
    parser.add_argument("--records-manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        if args.output.exists():
            raise ValueError(f"输出文件已存在，必须使用新的 attempt 路径：{args.output}")
        requirements = load_json(args.requirements)
        search = load_json(args.search_results)
        manifest = load_json(args.records_manifest)
        if requirements.get("status") != "ready":
            raise ValueError("requirements 的 status 必须为 ready")
        if search.get("status") != "ready":
            raise ValueError("search-results 的 status 必须为 ready")
        if search.get("filters_verified") is not True:
            raise ValueError("search-results 必须通过 filters_verified")
        validate_manifest_artifacts(search, manifest)
        result = build_ranking(requirements, search, manifest)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({
            "status": result["status"],
            "output": str(args.output),
            "record_count": result["record_count"],
            "eligible_count": result["eligible_count"],
            "unverified_count": result["unverified_count"],
            "excluded_count": result["excluded_count"],
            "error_count": len(result["errors"]),
        }, ensure_ascii=False))
        return 0 if result["status"] in NORMAL_STATUSES else 2
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
