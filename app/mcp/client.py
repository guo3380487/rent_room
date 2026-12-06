import asyncio
import json
import logging
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app.config import Settings

logger = logging.getLogger(__name__)


def _exception_summary(exc: BaseException) -> str:
    nested = getattr(exc, "exceptions", None)
    if nested:
        return "; ".join(_exception_summary(item) for item in nested)[:500]
    cause = exc.__cause__ or exc.__context__
    if cause and str(exc).startswith("unhandled errors in a TaskGroup"):
        return _exception_summary(cause)
    return f"{type(exc).__name__}: {exc}"[:300]


class MCPCallError(RuntimeError):
    def __init__(self, message: str, *, blocked: bool = False):
        super().__init__(message)
        self.blocked = blocked


class MCPClientManager:
    """Manage stdio sessions; stateful workflows must reuse one connection per session."""

    def __init__(self, settings: Settings):
        self.settings = settings

    async def call(self, server: str, tool: str, arguments: dict[str, Any]) -> Any:
        async with self.connect(server) as connection:
            return await connection.call(tool, arguments)

    @asynccontextmanager
    async def connect(self, server: str):
        command, args, cwd = self._server_config(server)
        if not command:
            raise MCPCallError(f"{server}_mcp_not_configured")
        params = StdioServerParameters(command=command, args=args, cwd=cwd)
        timeout = (
            self.settings.ziroom_search_timeout_seconds
            if server == "ziroom"
            else self.settings.mcp_call_timeout_seconds
        )
        try:
            async with asyncio.timeout(timeout):
                async with AsyncExitStack() as stack:
                    read, write = await stack.enter_async_context(stdio_client(params))
                    session = await stack.enter_async_context(ClientSession(read, write))
                    await session.initialize()
                    yield _MCPConnection(session)
        except TimeoutError as exc:
            raise MCPCallError(f"{server}_mcp_timeout") from exc
        except MCPCallError:
            raise
        except Exception as exc:
            logger.exception("MCP connection failed: server=%s", server)
            message = _exception_summary(exc)
            blocked = any(word in message.lower() for word in ("captcha", "验证码", "login", "登录", "access denied"))
            raise MCPCallError(message, blocked=blocked) from exc

    def _server_config(self, server: str) -> tuple[str | None, list[str], str | None]:
        if server == "ziroom":
            return self.settings.ziroom_mcp_command, self.settings.ziroom_mcp_args, self.settings.ziroom_mcp_cwd
        if server == "housing":
            return self.settings.housing_mcp_command, self.settings.housing_mcp_args, self.settings.housing_mcp_cwd
        raise ValueError(f"Unknown MCP server: {server}")

    @staticmethod
    def _decode_result(result: Any) -> Any:
        if getattr(result, "isError", False):
            text = " ".join(item.text for item in result.content if getattr(item, "text", None))
            lower = text.lower()
            blocked = any(word in lower for word in ("captcha", "验证码", "login", "登录", "access denied"))
            raise MCPCallError(text[:500] or "MCP tool returned an error", blocked=blocked)
        structured = getattr(result, "structuredContent", None)
        if structured is not None:
            # FastMCP tool responses may wrap the actual payload in a top-level
            # `result` key inside structuredContent.
            if isinstance(structured, dict) and set(structured) == {"result"}:
                return structured["result"]
            return structured
        text = "\n".join(item.text for item in result.content if getattr(item, "text", None))
        if not text:
            return {}
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"text": text}


class _MCPConnection:
    def __init__(self, session: ClientSession):
        self.session = session

    async def call(self, tool: str, arguments: dict[str, Any]) -> Any:
        result = await self.session.call_tool(tool, arguments)
        return MCPClientManager._decode_result(result)

    async def list_tools(self) -> list[dict[str, Any]]:
        result = await self.session.list_tools()
        return [
            {"name": tool.name, "description": tool.description}
            for tool in result.tools
        ]
