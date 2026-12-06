"""MCP tool definitions for the Ziroom rental search service."""

from __future__ import annotations

import os
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from .backends import FakeBackend, PlaywrightBackend
from .service import ZiroomService


def create_mcp_server(service: ZiroomService) -> MCPServer:
    server = MCPServer(
        name="ziroom-rental-search",
        title="自如租房搜索与详情抓取",
        description="连续筛选自如房源，或通过详情页 URL 抓取结构化房源信息。",
        version="0.1.0",
        instructions=(
            "抓取一个详情 URL 时直接调用 get_listing_detail，无需创建搜索会话。"
            "筛选房源时先创建搜索会话并读取筛选标签。所有后续搜索工具必须使用同一个 session_id，"
            "并按 state_version 串行调用。每次筛选后检查 has_results；若为 false，"
            "使用返回的 checkpoint 调用 restore_checkpoint。最终调用 get_results，"
            "并传入 expected_filters 验证全部保留条件。"
        ),
    )

    @server.tool(structured_output=True)
    async def create_search_session(city: str) -> dict[str, Any]:
        """为支持的城市创建连续的自如浏览器搜索会话。"""
        return await service.create_search_session(city)

    @server.tool(structured_output=True)
    async def get_filter_schema(session_id: str) -> dict[str, Any]:
        """读取当前页面的筛选字段、可选标签、已选值和状态版本。"""
        return await service.get_filter_schema(session_id)

    @server.tool(structured_output=True)
    async def search_location(
        session_id: str,
        keyword: str,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        """搜索一个小区、商圈或地铁站；多个用户答案应由 Agent 先选择一个。"""
        return await service.search_location(session_id, keyword, expected_version)

    @server.tool(structured_output=True)
    async def select_filter_option(
        session_id: str,
        field_id: str,
        option: str,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        """选择当前标签；页面未保留时返回 skipped=true，而不是工具错误。"""
        return await service.select_filter_option(
            session_id, field_id, option, expected_version
        )

    @server.tool(structured_output=True)
    async def set_filter_range(
        session_id: str,
        field_id: str,
        minimum: int | None = None,
        maximum: int | None = None,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        """设置租金等范围字段；当前页面实现支持 field_id=rent。"""
        return await service.set_filter_range(
            session_id, field_id, minimum, maximum, expected_version
        )

    @server.tool(structured_output=True)
    async def set_sort(
        session_id: str,
        option: str,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        """设置结果排序方式，例如价格或面积。"""
        return await service.set_sort(session_id, option, expected_version)

    @server.tool(structured_output=True)
    async def get_results(
        session_id: str,
        limit: int = 30,
        expected_filters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """返回房源名称、URL、当前全部条件及最终条件验证结果。"""
        return await service.get_results(session_id, limit, expected_filters)

    @server.tool(structured_output=True)
    async def get_listing_detail(
        url: str,
        timeout_seconds: int = 30,
        retries: int = 4,
        include_report: bool = True,
    ) -> dict[str, Any]:
        """抓取单个自如详情页 URL，返回结构化字段和可选中文 Markdown 报告。"""
        return await service.get_listing_detail(
            url, timeout_seconds, retries, include_report
        )

    @server.tool(structured_output=True)
    async def restore_checkpoint(
        session_id: str,
        checkpoint: str,
        expected_version: int | None = None,
        reason: str = "manual",
    ) -> dict[str, Any]:
        """恢复某次筛选操作前的完整状态；零结果时 reason 使用 empty_results。"""
        return await service.restore_checkpoint(
            session_id, checkpoint, expected_version, reason
        )

    @server.tool(structured_output=True)
    async def reset_filter(
        session_id: str,
        field_id: str,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        """将指定字段整体恢复为默认值，不影响其他已选字段。"""
        return await service.reset_filter(session_id, field_id, expected_version)

    @server.tool(structured_output=True)
    async def close_search_session(session_id: str) -> dict[str, Any]:
        """关闭搜索会话并释放对应的浏览器页面。"""
        return await service.close_search_session(session_id)

    return server


default_backend = (
    FakeBackend()
    if os.getenv("ZIROOM_BACKEND", "playwright").lower() == "fake"
    else PlaywrightBackend()
)
service = ZiroomService(default_backend)
mcp = create_mcp_server(service)


def main() -> None:
    transport = os.getenv("ZIROOM_TRANSPORT", "stdio").lower()
    if transport == "streamable-http":
        behind_proxy = os.getenv("ZIROOM_BEHIND_PROXY", "0").lower() in {
            "1",
            "true",
            "yes",
        }
        mcp.run(
            transport="streamable-http",
            host=os.getenv("ZIROOM_HOST", "127.0.0.1"),
            port=int(os.getenv("ZIROOM_PORT", "8000")),
            streamable_http_path=os.getenv("ZIROOM_MCP_PATH", "/mcp"),
            # Cloudflare Quick Tunnels do not support SSE. Return plain JSON
            # responses while retaining the stateful MCP transport session.
            json_response=True,
            stateless_http=False,
            # A Cloudflare Quick Tunnel forwards its random public hostname.
            # Explicit opt-in avoids the SDK's localhost-only Host allowlist;
            # keep ZIROOM_HOST bound to 127.0.0.1 when enabling this.
            transport_security=(
                TransportSecuritySettings(enable_dns_rebinding_protection=False)
                if behind_proxy
                else None
            ),
        )
        return
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
