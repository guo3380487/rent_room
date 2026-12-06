from __future__ import annotations

import pytest

from ziroom_mcp.backends import FakeBackend
from ziroom_mcp.server import create_mcp_server
from ziroom_mcp.service import ZiroomService


async def call(server, name: str, **arguments):
    result = await server.call_tool(name, arguments)
    assert result.is_error is False
    assert result.structured_content is not None
    return result.structured_content


@pytest.fixture
def mcp_server():
    return create_mcp_server(ZiroomService(FakeBackend()))


class NonRetainingLeaseBackend(FakeBackend):
    async def schema(self, handle):
        schema = await super().schema(handle)
        lease = next(
            field for field in schema["fields"] if field["field_id"] == "lease"
        )
        lease["options"].append("半年租（7-11个月）")
        return schema

    async def select_option(self, handle, field_id, option):
        if field_id == "lease" and option == "半年租（7-11个月）":
            return
        await super().select_option(handle, field_id, option)


@pytest.mark.asyncio
async def test_all_tools_are_registered(mcp_server):
    tools = await mcp_server.list_tools()
    assert [tool.name for tool in tools] == [
        "create_search_session",
        "get_filter_schema",
        "search_location",
        "select_filter_option",
        "set_filter_range",
        "set_sort",
        "get_results",
        "get_listing_detail",
        "restore_checkpoint",
        "reset_filter",
        "close_search_session",
    ]


@pytest.mark.asyncio
async def test_listing_detail_tool_is_stateless_and_structured(mcp_server):
    url = "https://wh.ziroom.com/x/123456.html"
    result = await call(
        mcp_server,
        "get_listing_detail",
        url=url,
        timeout_seconds=15,
        retries=2,
        include_report=True,
    )
    assert result["listing_id"] == "123456"
    assert result["url"] == url
    assert result["listing"]["payments"][0]["monthly_total"] == 1980
    assert result["report_markdown"].startswith("# 自如房源信息报告")


@pytest.mark.asyncio
async def test_every_tool_and_cumulative_state(mcp_server):
    created = await call(mcp_server, "create_search_session", city="武汉")
    session_id = created["session_id"]
    assert created["state_version"] == 0
    assert created["current_url"] == "https://wh.ziroom.com/z/?isOpen=1"

    schema = await call(mcp_server, "get_filter_schema", session_id=session_id)
    assert schema["state_version"] == 0
    assert {field["field_id"] for field in schema["fields"]} >= {
        "location",
        "area",
        "metro",
        "rental_type",
        "rent",
        "features",
        "direction",
        "lease",
        "status",
        "sort",
    }

    searched = await call(
        mcp_server,
        "search_location",
        session_id=session_id,
        keyword="光谷广场",
        expected_version=0,
    )
    assert searched["state_version"] == 1
    assert searched["active_filters"]["location"] == ["光谷广场"]

    conflict = await call(
        mcp_server,
        "select_filter_option",
        session_id=session_id,
        field_id="area",
        option="洪山",
        expected_version=1,
    )
    assert conflict["applied"] is False
    assert conflict["skipped"] is True
    assert conflict["reason"] == "location_mode_already_selected"
    assert conflict["covered_by"] == {
        "field_id": "location",
        "value": ["光谷广场"],
    }
    assert conflict["state_version"] == 1
    unchanged = await call(mcp_server, "get_filter_schema", session_id=session_id)
    assert unchanged["state_version"] == 1
    assert unchanged["active_filters"] == {"location": ["光谷广场"]}

    rental_type = await call(
        mcp_server,
        "select_filter_option",
        session_id=session_id,
        field_id="rental_type",
        option="合租",
        expected_version=1,
    )
    assert rental_type["state_version"] == 2

    rent = await call(
        mcp_server,
        "set_filter_range",
        session_id=session_id,
        field_id="rent",
        minimum=1500,
        maximum=2200,
        expected_version=2,
    )
    assert rent["state_version"] == 3
    assert rent["active_filters"]["rent"] == {"min": 1500, "max": 2200}

    feature = await call(
        mcp_server,
        "select_filter_option",
        session_id=session_id,
        field_id="features",
        option="近地铁",
        expected_version=3,
    )
    assert feature["state_version"] == 4
    assert feature["has_results"] is True

    unavailable = await call(
        mcp_server,
        "select_filter_option",
        session_id=session_id,
        field_id="features",
        option="独立厨房",
        expected_version=4,
    )
    assert unavailable["applied"] is False
    assert unavailable["skipped"] is True
    assert unavailable["reason"] == "option_unavailable"
    assert unavailable["state_version"] == 4
    assert unavailable["active_filters"] == feature["active_filters"]
    assert "近地铁" in unavailable["available_options"]

    duplicate = await call(
        mcp_server,
        "select_filter_option",
        session_id=session_id,
        field_id="features",
        option="近地铁",
        expected_version=4,
    )
    assert duplicate["skipped"] is True
    assert duplicate["reason"] == "already_applied"
    assert duplicate["state_version"] == 4

    sorted_result = await call(
        mcp_server,
        "set_sort",
        session_id=session_id,
        option="价格",
        expected_version=4,
    )
    assert sorted_result["state_version"] == 5
    assert sorted_result["active_filters"]["sort"] == ["价格"]

    results = await call(
        mcp_server,
        "get_results",
        session_id=session_id,
        limit=10,
        expected_filters={
            "location": ["光谷广场"],
            "rental_type": ["合租"],
            "rent": {"min": 1500, "max": 2200},
            "features": ["近地铁"],
            "sort": ["价格"],
        },
    )
    assert results["filters_verified"] is True
    assert results["has_results"] is True
    assert len(results["items"]) == 2

    empty = await call(
        mcp_server,
        "select_filter_option",
        session_id=session_id,
        field_id="features",
        option="可养宠物",
        expected_version=5,
    )
    assert empty["state_version"] == 6
    assert empty["has_results"] is False
    assert empty["active_filters"]["features"] == ["近地铁", "可养宠物"]

    restored = await call(
        mcp_server,
        "restore_checkpoint",
        session_id=session_id,
        checkpoint=empty["checkpoint"],
        expected_version=6,
        reason="empty_results",
    )
    assert restored["state_version"] == 7
    assert restored["active_filters"]["features"] == ["近地铁"]
    assert restored["has_results"] is True
    assert restored["rejected_filters"][-1]["value"] == "可养宠物"

    reset = await call(
        mcp_server,
        "reset_filter",
        session_id=session_id,
        field_id="location",
        expected_version=7,
    )
    assert reset["state_version"] == 8
    assert "location" not in reset["active_filters"]

    area = await call(
        mcp_server,
        "select_filter_option",
        session_id=session_id,
        field_id="area",
        option="洪山",
        expected_version=8,
    )
    assert area["state_version"] == 9
    assert area["active_filters"]["area"] == ["洪山"]

    closed = await call(
        mcp_server,
        "close_search_session",
        session_id=session_id,
    )
    assert closed == {"session_id": session_id, "closed": True}


@pytest.mark.asyncio
async def test_final_verification_reports_missing_filters(mcp_server):
    created = await call(mcp_server, "create_search_session", city="上海")
    result = await call(
        mcp_server,
        "get_results",
        session_id=created["session_id"],
        expected_filters={"direction": ["南"]},
    )
    assert result["filters_verified"] is False
    assert result["filter_mismatches"] == [
        {"field_id": "direction", "expected": ["南"], "actual": None}
    ]


@pytest.mark.asyncio
async def test_state_version_rejects_stale_agent_call(mcp_server):
    created = await call(mcp_server, "create_search_session", city="北京")
    session_id = created["session_id"]
    await call(
        mcp_server,
        "select_filter_option",
        session_id=session_id,
        field_id="direction",
        option="南",
        expected_version=0,
    )
    # MCP SDK 2 wraps unexpected tool errors with a generic name while retaining
    # the concrete stale-version exception as the cause.
    with pytest.raises(Exception, match="Error executing tool set_sort") as error:
        await mcp_server.call_tool(
            "set_sort",
            {"session_id": session_id, "option": "价格", "expected_version": 0},
        )
    assert "状态版本冲突" in str(error.value.__cause__)


@pytest.mark.asyncio
async def test_page_not_retaining_option_returns_structured_skip():
    service = ZiroomService(NonRetainingLeaseBackend())
    server = create_mcp_server(service)
    created = await call(server, "create_search_session", city="武汉")
    session_id = created["session_id"]

    result = await call(
        server,
        "select_filter_option",
        session_id=session_id,
        field_id="lease",
        option="半年租（7-11个月）",
        expected_version="0",
    )

    assert result["applied"] is False
    assert result["skipped"] is True
    assert result["state_changed"] is False
    assert result["restored"] is True
    assert result["reason"] == "page_did_not_retain_option"
    assert result["state_version"] == 0
    assert result["active_filters"] == {}
    assert "半年租（7-11个月）" in result["available_options"]
    assert service.sessions[session_id].checkpoints == {}
