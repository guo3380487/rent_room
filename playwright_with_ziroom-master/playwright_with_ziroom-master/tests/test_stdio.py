from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


@pytest.mark.asyncio
async def test_stdio_handshake_list_and_call_tools():
    project_root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.update(
        {
            "PYTHONPATH": str(project_root / "src"),
            "PYTHONUTF8": "1",
            "ZIROOM_BACKEND": "fake",
        }
    )
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "ziroom_mcp"],
        env=env,
    )

    async with stdio_client(parameters) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = [tool.name for tool in tools.tools]
            assert names == [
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

            created = await session.call_tool(
                "create_search_session", {"city": "武汉"}
            )
            assert created.is_error is False
            assert created.structured_content["city"] == "武汉"

            closed = await session.call_tool(
                "close_search_session",
                {"session_id": created.structured_content["session_id"]},
            )
            assert closed.is_error is False
            assert closed.structured_content["closed"] is True
