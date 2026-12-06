import logging
from typing import Any

from app.domain.models import SearchCriteria
from app.mcp.client import MCPCallError, MCPClientManager

logger = logging.getLogger(__name__)


class ZiroomAdapter:
    def __init__(self, client: MCPClientManager):
        self.client = client

    async def search(self, criteria: SearchCriteria) -> dict[str, Any]:
        session_id: str | None = None
        async with self.client.connect("ziroom") as connection:
            try:
                created = await connection.call("create_search_session", {"city": criteria.city or "北京"})
                if not isinstance(created, dict):
                    raise MCPCallError("ziroom_create_session_invalid_response")
                session_id = created.get("session_id")
                if not session_id:
                    raise MCPCallError("ziroom_session_id_missing")

                schema = await connection.call("get_filter_schema", {"session_id": session_id})
                version = self._version(created, schema)
                version = await self._apply_supported_filters(connection, session_id, version, criteria, schema)
                result = await connection.call(
                    "get_results",
                    {
                        "session_id": session_id,
                        "limit": criteria.limit,
                        "expected_filters": self._expected(criteria),
                    },
                )
                if not isinstance(result, dict):
                    raise MCPCallError("ziroom_results_invalid_response")
                result.setdefault("warnings", [])
                if criteria.rooms is not None:
                    result["warnings"].append(
                        "Ziroom MCP has no direct rooms filter; room count was not applied."
                    )
                if criteria.district and not any(
                    item.get("field_id") == "location" for item in schema.get("fields", [])
                ):
                    result["warnings"].append(
                        "Ziroom MCP location search may not be equivalent to a district filter."
                    )
                return result
            finally:
                if session_id:
                    try:
                        await connection.call("close_search_session", {"session_id": session_id})
                    except MCPCallError:
                        logger.warning("Could not close Ziroom search session %s", session_id)

    async def _apply_supported_filters(
        self, connection: Any, session_id: str, version: int | str | None, criteria: SearchCriteria, schema: Any
    ) -> int | str | None:
        """Apply only schema-described rent filters; never attempt to defeat access controls."""
        fields = schema.get("fields", []) if isinstance(schema, dict) else []
        by_id = {
            str(item.get("field_id")): item for item in fields if isinstance(item, dict) and item.get("field_id")
        }
        names = set(by_id)
        location = criteria.district or criteria.city
        if location and "location" in names:
            response = await connection.call(
                "search_location", {"session_id": session_id, "keyword": location, "expected_version": version}
            )
            version = self._version(response, None) or version
            if response.get("has_results") is False and response.get("checkpoint"):
                restored = await connection.call(
                    "restore_checkpoint",
                    {
                        "session_id": session_id,
                        "checkpoint": response["checkpoint"],
                        "expected_version": version,
                        "reason": "empty_results",
                    },
                )
                version = self._version(restored, None) or version
        elif location and "area" in names:
            area = next((str(option) for option in by_id["area"].get("options", []) if location in str(option)), None)
            if area:
                response = await connection.call(
                    "select_filter_option",
                    {"session_id": session_id, "field_id": "area", "option": area, "expected_version": version},
                )
                version = self._version(response, None) or version
                if response.get("has_results") is False and response.get("checkpoint"):
                    restored = await connection.call(
                        "restore_checkpoint",
                        {
                            "session_id": session_id,
                            "checkpoint": response["checkpoint"],
                            "expected_version": version,
                            "reason": "empty_results",
                        },
                    )
                    version = self._version(restored, None) or version
        low, high = criteria.price_min, criteria.price_max
        if (low is not None or high is not None) and "rent" in names:
            response = await connection.call(
                "set_filter_range",
                {
                    "session_id": session_id,
                    "field_id": "rent",
                    "minimum": low,
                    "maximum": high,
                    "expected_version": version,
                },
            )
            version = self._version(response, None) or version
            if response.get("has_results") is False and response.get("checkpoint"):
                restored = await connection.call(
                    "restore_checkpoint",
                    {
                        "session_id": session_id,
                        "checkpoint": response["checkpoint"],
                        "expected_version": version,
                        "reason": "empty_results",
                    },
                )
                version = self._version(restored, None) or version
        # Ziroom's listing model is shared-room centric; room counts are not a direct room filter.
        # Don't guess a UI option. Leave bedroom intent in expected_filters for verification.
        return version

    @staticmethod
    def _version(*responses: Any) -> int | str | None:
        for response in responses:
            if isinstance(response, dict):
                value = response.get("state_version")
                if value is not None:
                    return value
        return None

    @staticmethod
    def _expected(criteria: SearchCriteria) -> dict[str, Any]:
        expected: dict[str, Any] = {}
        if criteria.district or criteria.city:
            expected["location"] = criteria.district or criteria.city
        if criteria.price_min is not None or criteria.price_max is not None:
            expected["rent"] = {"min": criteria.price_min, "max": criteria.price_max}
        return expected


class HousingWebAdapter:
    def __init__(self, client: MCPClientManager, max_details: int = 3):
        self.client = client
        self.max_details = max_details

    async def search(self, criteria: SearchCriteria) -> dict[str, Any]:
        result = await self.client.call(
            "housing",
            "search_listings",
            {"req": criteria.model_dump(exclude_none=True, exclude={"source_preference"})},
        )
        if not isinstance(result, dict):
            raise MCPCallError("housing_search_invalid_response")
        rows = result.get("items", result.get("results", []))
        # Detail requests are deliberately bounded and only for valid public HTTP(S) listing URLs.
        detailed = []
        for row in rows[: self.max_details]:
            url = row.get("url") if isinstance(row, dict) else None
            row_warnings = row.get("warnings", []) if isinstance(row, dict) else []
            if any("captcha" in str(warning).lower() or "验证码" in str(warning) for warning in row_warnings):
                continue
            if isinstance(url, str) and url.startswith(("https://", "http://")):
                try:
                    detail = await self.client.call("housing", "get_listing_detail", {"url": url})
                    detailed.append(detail)
                except MCPCallError:
                    continue
        if detailed:
            result["details"] = detailed
        return result
