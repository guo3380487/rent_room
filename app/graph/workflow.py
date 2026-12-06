import re
from typing import Any

from langgraph.graph import END, START, StateGraph

from app.config import Settings
from app.domain.models import Listing, SearchCriteria
from app.domain.normalize import merge_listings, normalize_listing
from app.graph.state import AgentState
from app.llm import RentalLLM
from app.mcp.adapters import HousingWebAdapter, ZiroomAdapter
from app.mcp.client import MCPCallError


def parse_criteria(message: str, supplied: SearchCriteria | None = None) -> SearchCriteria:
    if supplied:
        return supplied
    text = message.strip()
    data: dict[str, Any] = {"keywords": text or None}
    cities = ("北京", "上海", "广州", "深圳", "杭州", "成都", "南京", "武汉", "苏州", "天津", "重庆")
    data["city"] = next((city for city in cities if city in text), None)
    districts = (
        "浦东", "黄浦", "徐汇", "长宁", "静安", "普陀", "虹口", "杨浦", "闵行", "宝山", "嘉定", "松江",
        "朝阳", "海淀", "东城", "西城", "丰台", "石景山", "通州", "天河", "越秀", "海珠", "福田", "南山",
        "滨江", "余杭", "西湖", "武侯", "锦江", "高新", "江岸", "洪山", "鼓楼", "园区",
    )
    data["district"] = next((district for district in districts if district in text), None)
    budget = re.search(r"(\d{1,6})\s*[-~至到]\s*(\d{1,6})\s*(?:元|块)?", text)
    if budget:
        data["price_min"], data["price_max"] = int(budget.group(1)), int(budget.group(2))
    else:
        # Accept common Chinese orderings: "2000元以内", "预算2000以内", "不超过2000元".
        upper_patterns = (
            r"(?:预算|不超过|至多|最多|以内)\s*(\d{1,6})\s*(?:元|块)?",
            r"(\d{1,6})\s*(?:元|块)?\s*(?:以内|以下|以下预算|封顶以内)",
        )
        for pattern in upper_patterns:
            single = re.search(pattern, text)
            if single:
                data["price_max"] = int(single.group(1))
                break
    room = re.search(r"([一二两三四五六七八九1-9])\s*室", text)
    if room:
        data["rooms"] = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5}.get(
            room.group(1), int(room.group(1)) if room.group(1).isdigit() else None
        )
    if "只看自如" in text or "仅自如" in text:
        data["source_preference"] = "ziroom_only"
    return SearchCriteria(**data)


def build_graph(ziroom: ZiroomAdapter, housing: HousingWebAdapter, settings: Settings, llm: RentalLLM | None = None):
    async def prepare(state: AgentState) -> AgentState:
        message = state.get("message", "")
        model_status = dict(state.get("model_status", {}))
        warnings = list(state.get("warnings", []))
        if state.get("criteria"):
            criteria = state["criteria"]
        elif llm and llm.enabled and message.strip():
            try:
                criteria = await llm.extract_criteria(message)
                model_status["criteria_extraction"] = {"ok": True, "model": settings.openai_model}
            except Exception as exc:  # noqa: BLE001 - fall back to deterministic extraction
                criteria = parse_criteria(message)
                error = f"{type(exc).__name__}: {exc}"[:200]
                model_status["criteria_extraction"] = {"ok": False, "error": error}
                warnings.append(f"llm_criteria_extraction_failed:{type(exc).__name__}")
        else:
            criteria = parse_criteria(message)
            model_status["criteria_extraction"] = {"ok": False, "error": "llm_not_configured"}
            if llm:
                warnings.append("llm_not_configured_used_rule_based_extraction")
        questions: list[str] = []
        if not criteria.city:
            questions.append("想在哪个城市找房？")
        return {
            "criteria": criteria,
            "source_preference": criteria.source_preference,
            "follow_up_questions": questions,
            "model_status": model_status,
            "warnings": warnings,
        }

    async def search_ziroom(state: AgentState) -> AgentState:
        status = dict(state.get("source_status", {}))
        warnings = list(state.get("warnings", []))
        try:
            payload = await ziroom.search(state["criteria"])
            rows = payload.get("items", payload.get("results", []))
            normalized_rows = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                item = dict(row)
                item["title"] = item.get("title") or item.get("name")
                url = item.get("url")
                if isinstance(url, str) and url.startswith("//"):
                    item["url"] = f"https:{url}"
                normalized_rows.append(item)
            details_by_url: dict[str, dict[str, Any]] = {}
            if state["criteria"].price_min is not None or state["criteria"].price_max is not None:
                for item in normalized_rows[: min(5, state["criteria"].limit)]:
                    url = item.get("url")
                    if isinstance(url, str) and url.startswith("https://"):
                        try:
                            detail = await ziroom.client.call(
                                "ziroom",
                                "get_listing_detail",
                                {"url": url, "timeout_seconds": 25, "retries": 2, "include_report": False},
                            )
                            if isinstance(detail, dict):
                                details_by_url[url] = detail.get("listing", detail)
                        except MCPCallError as exc:
                            item.setdefault("warnings", []).append(f"price_verification_failed:{exc}")
            enriched_rows = []
            for item in normalized_rows:
                detail = details_by_url.get(str(item.get("url")), {})
                enriched = dict(item)
                enriched.update({key: value for key, value in detail.items() if value is not None})
                enriched["title"] = enriched.get("title") or enriched.get("name")
                enriched_rows.append(enriched)
            items = [normalize_listing(row, "ziroom", state["criteria"]) for row in enriched_rows]
            items, rejected_budget, unverified_budget = _filter_budget(items, state["criteria"])
            blocked = _payload_blocked(payload)
            provider_warnings = list(payload.get("warnings", []))
            if rejected_budget:
                provider_warnings.append(f"filtered_over_budget_listings:{rejected_budget}")
            if unverified_budget:
                provider_warnings.append(f"filtered_unverified_price_listings:{unverified_budget}")
            status["ziroom"] = {
                "ok": not blocked,
                "blocked": blocked,
                "count": len(items),
                "warnings": provider_warnings,
            }
            warnings.extend(str(item) for item in payload.get("warnings", []))
            if blocked:
                warnings.append("Ziroom access was blocked; automatic Ziroom requests stopped.")
            if rejected_budget:
                warnings.append(f"ziroom_filtered_over_budget:{rejected_budget}")
            if unverified_budget:
                warnings.append(f"ziroom_filtered_unverified_price:{unverified_budget}")
            return {"ziroom_results": items, "source_status": status, "warnings": warnings}
        except MCPCallError as exc:
            status["ziroom"] = {"ok": False, "blocked": exc.blocked, "error": str(exc)}
            warnings.append(f"ziroom_search_failed:{exc}")
            return {"ziroom_results": [], "source_status": status, "warnings": warnings}
        except Exception as exc:  # noqa: BLE001 - provider boundary must degrade independently
            status["ziroom"] = {"ok": False, "blocked": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
            warnings.append(f"ziroom_search_failed:{type(exc).__name__}")
            return {"ziroom_results": [], "source_status": status, "warnings": warnings}

    async def search_web(state: AgentState) -> AgentState:
        status = dict(state.get("source_status", {}))
        warnings = list(state.get("warnings", []))
        try:
            payload = await housing.search(state["criteria"])
            rows = payload.get("results", [])
            details = payload.get("details", [])
            detail_by_url = {
                str(item.get("url")): item for item in details if isinstance(item, dict) and item.get("url")
            }
            items: list[Listing] = []
            rejected_challenges = 0
            for row in rows:
                if not isinstance(row, dict):
                    continue
                row_warnings = row.get("warnings", [])
                row_title = str(row.get("title") or "")
                if any("captcha" in str(warning).lower() or "验证码" in str(warning) for warning in row_warnings):
                    rejected_challenges += 1
                    continue
                if any(term in row_title.lower() for term in ("验证码", "captcha", "安全验证")):
                    rejected_challenges += 1
                    continue
                combined = dict(row)
                detail = detail_by_url.get(str(row.get("url")))
                if detail:
                    listing = detail.get("listing", detail)
                    if isinstance(listing, dict):
                        combined.update({k: v for k, v in listing.items() if v is not None})
                items.append(normalize_listing(combined, "web_search", state["criteria"]))
            items, rejected_budget, unverified_budget = _filter_budget(items, state["criteria"])
            provider_warnings = list(payload.get("warnings", []))
            if rejected_budget:
                provider_warnings.append(f"filtered_over_budget_listings:{rejected_budget}")
                warnings.append(f"web_search_filtered_over_budget:{rejected_budget}")
            if unverified_budget:
                provider_warnings.append(f"filtered_unverified_price_listings:{unverified_budget}")
                warnings.append(f"web_search_filtered_unverified_price:{unverified_budget}")
            if rejected_challenges:
                provider_warnings.append(f"filtered_access_challenge_pages:{rejected_challenges}")
                warnings.append("web_search_filtered_access_challenge_pages")
            if not items:
                provider_warnings.append("no_listings_returned_by_web_search")
                warnings.append("web_search_returned_no_listings")
            status["web_search"] = {
                "ok": True,
                "count": len(items),
                "query": payload.get("query"),
                "warnings": provider_warnings,
            }
            warnings.extend(str(item) for item in payload.get("warnings", []))
            return {"web_results": items, "source_status": status, "warnings": warnings}
        except MCPCallError as exc:
            status["web_search"] = {"ok": False, "error": str(exc)}
            warnings.append(f"web_search_failed:{exc}")
            return {"web_results": [], "source_status": status, "warnings": warnings}
        except Exception as exc:  # noqa: BLE001 - provider boundary must degrade independently
            status["web_search"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
            warnings.append(f"web_search_failed:{type(exc).__name__}")
            return {"web_results": [], "source_status": status, "warnings": warnings}

    async def finish(state: AgentState) -> AgentState:
        criteria = state["criteria"]
        groups = [state.get("ziroom_results", [])]
        if criteria.source_preference != "ziroom_only":
            groups.append(state.get("web_results", []))
        listings = merge_listings(groups, criteria.limit)
        count = len(listings)
        text = f"找到 {count} 条候选房源。"
        if count:
            text += "结果按来源分别标注；房源是否仍可租尚未由平台确认。"
        else:
            text = "目前没有取得可展示的房源结果，请尝试调整条件或稍后重试。"
        warnings = list(state.get("warnings", []))
        model_status = dict(state.get("model_status", {}))
        if state.get("follow_up_questions"):
            return {"listings": listings, "response": "请补充找房城市后我再帮你检索。", "model_status": model_status}
        if llm and llm.enabled:
            try:
                text = await llm.summarize(state.get("message", ""), criteria, [item.model_dump(mode="json") for item in listings], warnings)
                model_status["response_generation"] = {"ok": True, "model": settings.openai_model}
            except Exception as exc:  # noqa: BLE001 - deterministic response is the safe fallback
                model_status["response_generation"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
                warnings.append(f"llm_response_generation_failed:{type(exc).__name__}")
        return {"listings": listings, "response": text, "model_status": model_status}

    def route_after_prepare(state: AgentState) -> str:
        return "finish" if state.get("follow_up_questions") else "search_ziroom"

    def route_after_ziroom(state: AgentState) -> str:
        if state.get("source_preference") == "ziroom_only":
            return "finish"
        status = state.get("source_status", {}).get("ziroom", {})
        sufficient = status.get("ok") and status.get("count", 0) >= settings.min_results_before_fallback
        return "finish" if sufficient else "search_web"

    graph = StateGraph(AgentState)
    graph.add_node("prepare", prepare)
    graph.add_node("search_ziroom", search_ziroom)
    graph.add_node("search_web", search_web)
    graph.add_node("finish", finish)
    graph.add_edge(START, "prepare")
    graph.add_conditional_edges("prepare", route_after_prepare, {"finish": "finish", "search_ziroom": "search_ziroom"})
    graph.add_conditional_edges("search_ziroom", route_after_ziroom, {"finish": "finish", "search_web": "search_web"})
    graph.add_edge("search_web", "finish")
    graph.add_edge("finish", END)
    return graph.compile()


def _payload_blocked(payload: dict[str, Any]) -> bool:
    text = str(payload).lower()
    return any(term in text for term in ("possible_captcha", "captcha", "验证码", "login_required", "登录要求", "access_denied"))


def _monthly_rent(value: Any) -> float | None:
    """Parse a rent value only when it has an explicit rent/currency marker."""
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    # Search-result titles often contain budget ranges (e.g. "5000-8000元租房列表"),
    # not an individual listing's rent. Do not interpret the first endpoint as price.
    if re.search(r"\d\s*[-~至到]\s*\d", text):
        return None
    if not re.search(r"(?:¥|￥|元|CNY|人民币|/\s*月|每月|月租)", text, re.IGNORECASE):
        return None
    match = re.search(
        r"(?:¥|￥)?\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*(?:元)?\s*(?:/\s*月|每月|月租|CNY)?",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    try:
        return float(match.group(1).replace(",", ""))
    except ValueError:
        return None


def _listing_monthly_rent(listing: Listing) -> float | None:
    """Prefer explicit Ziroom detail rent; fall back to the normalized price field."""
    raw = listing.raw
    for key in ("monthly_rent", "rent_monthly"):
        parsed = _monthly_rent(raw.get(key))
        if parsed is not None:
            return parsed
    payments = raw.get("payments")
    if isinstance(payments, list):
        values = [
            parsed
            for row in payments
            if isinstance(row, dict)
            for parsed in [_monthly_rent(row.get("rent"))]
            if parsed is not None
        ]
        if values:
            return min(values)
    # The Ziroom detail shape places payment breakdown under listing.payments.
    detail_listing = raw.get("listing")
    if isinstance(detail_listing, dict):
        payments = detail_listing.get("payments")
        if isinstance(payments, list):
            values = [
                parsed
                for row in payments
                if isinstance(row, dict)
                for parsed in [_monthly_rent(row.get("rent"))]
                if parsed is not None
            ]
            if values:
                return min(values)
    extracted = raw.get("extracted")
    if isinstance(extracted, dict):
        structured = extracted.get("structured")
        if isinstance(structured, dict):
            offers = structured.get("offers")
            if isinstance(offers, dict):
                price = offers.get("price")
                parsed = _monthly_rent(price)
                if parsed is None and offers.get("priceCurrency") in {"CNY", "RMB"}:
                    parsed = _monthly_rent(f"{price} CNY")
                if parsed is not None:
                    return parsed
        meta = extracted.get("meta")
        if isinstance(meta, dict):
            parsed = _monthly_rent(" ".join(str(meta.get(key) or "") for key in ("og:title", "title", "description")))
            if parsed is not None:
                return parsed
    return _monthly_rent(listing.price)


def _filter_budget(listings: list[Listing], criteria: SearchCriteria) -> tuple[list[Listing], int, int]:
    """Enforce rent bounds after provider retrieval; unknown prices never satisfy a budget."""
    if criteria.price_min is None and criteria.price_max is None:
        return listings, 0, 0
    accepted: list[Listing] = []
    over_budget = 0
    unverified = 0
    for listing in listings:
        rent = _listing_monthly_rent(listing)
        if rent is None:
            unverified += 1
            continue
        if criteria.price_min is not None and rent < criteria.price_min:
            over_budget += 1
            continue
        if criteria.price_max is not None and rent > criteria.price_max:
            over_budget += 1
            continue
        listing.price = rent
        accepted.append(listing)
    return accepted, over_budget, unverified
