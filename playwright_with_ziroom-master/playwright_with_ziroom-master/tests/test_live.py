from __future__ import annotations

import os

import pytest

from ziroom_mcp.backends import PlaywrightBackend
from ziroom_mcp.service import ZiroomService


pytestmark = pytest.mark.live


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("ZIROOM_LIVE_TEST") != "1",
    reason="set ZIROOM_LIVE_TEST=1 to run live website tests",
)
async def test_live_create_schema_results_and_close():
    backend = PlaywrightBackend(headless=False)
    service = ZiroomService(backend)
    created = await service.create_search_session("武汉")
    session_id = created["session_id"]
    try:
        field_ids = {field["field_id"] for field in created["fields"]}
        assert {"area", "metro", "rental_type", "rent", "features", "sort"} <= field_ids
        result = await service.get_results(session_id, limit=3)
        assert result["current_url"].startswith("https://wh.ziroom.com/z/")
        assert result["count_on_page"] >= len(result["items"])

        searched = await service.search_location(
            session_id, "光谷广场", expected_version=0
        )
        with pytest.raises(RuntimeError, match="互斥的找房方式"):
            await service.select_filter_option(
                session_id,
                "area",
                "洪山",
                expected_version=searched["state_version"],
            )
        unchanged = await service.get_filter_schema(session_id)
        assert unchanged["state_version"] == searched["state_version"]
        assert "location" in unchanged["active_filters"]
        assert "area" not in unchanged["active_filters"]
        restored = await service.restore_checkpoint(
            session_id,
            searched["checkpoint"],
            expected_version=searched["state_version"],
        )

        area = await service.select_filter_option(
            session_id,
            "area",
            "洪山",
            expected_version=restored["state_version"],
        )
        restored = await service.restore_checkpoint(
            session_id,
            area["checkpoint"],
            expected_version=area["state_version"],
        )

        rental_type = await service.select_filter_option(
            session_id,
            "rental_type",
            "合租",
            expected_version=restored["state_version"],
        )
        reset = await service.reset_filter(
            session_id,
            "rental_type",
            expected_version=rental_type["state_version"],
        )

        rent = await service.set_filter_range(
            session_id,
            "rent",
            1500,
            2200,
            expected_version=reset["state_version"],
        )
        restored = await service.restore_checkpoint(
            session_id,
            rent["checkpoint"],
            expected_version=rent["state_version"],
        )

        sorted_result = await service.set_sort(
            session_id,
            "价格",
            expected_version=restored["state_version"],
        )
        restored = await service.restore_checkpoint(
            session_id,
            sorted_result["checkpoint"],
            expected_version=sorted_result["state_version"],
        )
        assert restored["active_filters"] == {}

        final = await service.get_results(session_id, limit=3, expected_filters={})
        assert final["filters_verified"] is True
    finally:
        await service.close_search_session(session_id)
        await backend.shutdown()


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("ZIROOM_LIVE_TEST") != "1",
    reason="set ZIROOM_LIVE_TEST=1 to run live website tests",
)
async def test_live_listing_detail_uses_playwright():
    backend = PlaywrightBackend(headless=False)
    service = ZiroomService(backend)
    try:
        result = await service.get_listing_detail(
            os.getenv(
                "ZIROOM_LIVE_DETAIL_URL",
                "https://wh.ziroom.com/x/796030388.html",
            )
        )
        assert result["listing_id"].isdigit()
        assert result["listing"]["title"]
        assert result["listing"]["payments"]
        assert result["report_markdown"].startswith("# 自如房源信息报告")
    finally:
        await backend.shutdown()


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("ZIROOM_LIVE_TEST") != "1",
    reason="set ZIROOM_LIVE_TEST=1 to run live website tests",
)
async def test_live_hidden_filter_remains_clickable_after_navigation():
    backend = PlaywrightBackend(headless=False)
    service = ZiroomService(backend)
    created = await service.create_search_session("武汉")
    session_id = created["session_id"]
    try:
        searched = await service.search_location(
            session_id, "光谷广场", expected_version=0
        )
        rental_type = await service.select_filter_option(
            session_id,
            "rental_type",
            "合租",
            expected_version=searched["state_version"],
        )
        rent = await service.set_filter_range(
            session_id,
            "rent",
            1500,
            2200,
            expected_version=rental_type["state_version"],
        )
        feature = await service.select_filter_option(
            session_id,
            "features",
            "近地铁",
            expected_version=rent["state_version"],
        )

        assert feature["active_filters"]["features"] == ["近地铁"]
        assert "isOpen=1" in feature["current_url"]
        assert "qwd=" in feature["current_url"]
        assert "cp=1500TO2200" in feature["current_url"]

        unavailable = await service.select_filter_option(
            session_id,
            "features",
            "独立厨房",
            expected_version=feature["state_version"],
        )
        assert unavailable["skipped"] is True
        assert unavailable["reason"] == "option_unavailable"
        assert unavailable["state_version"] == feature["state_version"]
        assert unavailable["active_filters"] == feature["active_filters"]

        lease = await service.select_filter_option(
            session_id,
            "lease",
            "长租1年",
            expected_version=unavailable["state_version"],
        )
        assert lease["active_filters"]["lease"] == ["长租1年"]
        assert "isOpen=1" in lease["current_url"]
    finally:
        await service.close_search_session(session_id)
        await backend.shutdown()
