"""Stateful application service behind the MCP tools."""

from __future__ import annotations

import copy
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from .backends import BrowserBackend
from .models import CITY_URLS, Checkpoint, SearchSession


class ZiroomService:
    FIND_WAY_FIELDS = frozenset({"location", "area", "metro"})

    def __init__(self, backend: BrowserBackend):
        self.backend = backend
        self.sessions: dict[str, SearchSession] = {}

    async def get_listing_detail(
        self,
        url: str,
        timeout_seconds: int = 30,
        retries: int = 4,
        include_report: bool = True,
    ) -> dict[str, Any]:
        """Crawl one detail URL in an isolated Playwright browser context."""
        return await self.backend.get_listing_detail(
            url,
            timeout_seconds,
            retries,
            include_report,
        )

    async def create_search_session(self, city: str) -> dict[str, Any]:
        if city not in CITY_URLS:
            raise ValueError(f"不支持城市“{city}”；可用城市：{'、'.join(CITY_URLS)}")
        handle = await self.backend.open(city, CITY_URLS[city])
        session_id = f"ziroom_{uuid.uuid4().hex}"
        session = SearchSession(session_id=session_id, city=city, handle=handle)
        self.sessions[session_id] = session
        schema = await self.backend.schema(handle)
        snapshot = await self.backend.snapshot(handle)
        return {
            "session_id": session_id,
            "city": city,
            "current_url": snapshot.url,
            "state_version": session.version,
            "active_filters": snapshot.active_filters,
            **schema,
        }

    async def get_filter_schema(self, session_id: str) -> dict[str, Any]:
        session = self._session(session_id)
        async with session.lock:
            schema = await self.backend.schema(session.handle)
            snapshot = await self.backend.snapshot(session.handle)
            return {
                "session_id": session_id,
                "state_version": session.version,
                "current_url": snapshot.url,
                "active_filters": snapshot.active_filters,
                **schema,
            }

    async def search_location(
        self, session_id: str, keyword: str, expected_version: int | None = None
    ) -> dict[str, Any]:
        if not keyword.strip():
            raise ValueError("keyword 不能为空")
        return await self._mutate(
            session_id,
            expected_version,
            field_id="location",
            action={"tool": "search_location", "field_id": "location", "value": keyword},
            operation=lambda handle: self.backend.search_location(handle, keyword.strip()),
        )

    async def select_filter_option(
        self,
        session_id: str,
        field_id: str,
        option: str,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        if not option.strip():
            raise ValueError("option 不能为空")
        return await self._mutate(
            session_id,
            expected_version,
            field_id=field_id,
            action={
                "tool": "select_filter_option",
                "field_id": field_id,
                "value": option,
            },
            operation=lambda handle: self.backend.select_option(handle, field_id, option),
        )

    async def set_filter_range(
        self,
        session_id: str,
        field_id: str,
        minimum: int | None = None,
        maximum: int | None = None,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        if minimum is None and maximum is None:
            raise ValueError("minimum 和 maximum 不能同时为空")
        if minimum is not None and minimum < 0:
            raise ValueError("minimum 不能小于 0")
        if maximum is not None and maximum < 0:
            raise ValueError("maximum 不能小于 0")
        if minimum is not None and maximum is not None and minimum > maximum:
            raise ValueError("minimum 不能大于 maximum")
        return await self._mutate(
            session_id,
            expected_version,
            field_id=field_id,
            action={
                "tool": "set_filter_range",
                "field_id": field_id,
                "value": {"min": minimum, "max": maximum},
            },
            operation=lambda handle: self.backend.set_range(
                handle, field_id, minimum, maximum
            ),
        )

    async def set_sort(
        self, session_id: str, option: str, expected_version: int | None = None
    ) -> dict[str, Any]:
        return await self._mutate(
            session_id,
            expected_version,
            field_id="sort",
            action={"tool": "set_sort", "field_id": "sort", "value": option},
            operation=lambda handle: self.backend.set_sort(handle, option),
        )

    async def get_results(
        self,
        session_id: str,
        limit: int = 30,
        expected_filters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise ValueError("limit 必须在 1 到 100 之间")
        session = self._session(session_id)
        async with session.lock:
            result = await self.backend.results(session.handle, limit)
            snapshot = await self.backend.snapshot(session.handle)
            mismatches = self._filter_mismatches(
                expected_filters or {}, snapshot.active_filters
            )
            return {
                "session_id": session_id,
                "state_version": session.version,
                "active_filters": snapshot.active_filters,
                "rejected_filters": copy.deepcopy(session.rejected_filters),
                "filters_verified": not mismatches,
                "filter_mismatches": mismatches,
                **result,
            }

    async def restore_checkpoint(
        self,
        session_id: str,
        checkpoint: str,
        expected_version: int | None = None,
        reason: str = "manual",
    ) -> dict[str, Any]:
        session = self._session(session_id)
        async with session.lock:
            self._check_version(session, expected_version)
            saved = session.checkpoints.get(checkpoint)
            if saved is None:
                raise ValueError(f"检查点不存在：{checkpoint}")
            await self.backend.restore(session.handle, saved.snapshot)
            session.version += 1
            if reason == "empty_results":
                rejected = copy.deepcopy(saved.action)
                rejected["reason"] = reason
                session.rejected_filters.append(rejected)
            session.checkpoints.pop(checkpoint, None)
            snapshot = await self.backend.snapshot(session.handle)
            result = await self.backend.results(session.handle, 1)
            return {
                "session_id": session_id,
                "restored": True,
                "restored_action": saved.action,
                "state_version": session.version,
                "active_filters": snapshot.active_filters,
                "current_url": snapshot.url,
                "has_results": result["has_results"],
                "rejected_filters": copy.deepcopy(session.rejected_filters),
            }

    async def reset_filter(
        self,
        session_id: str,
        field_id: str,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        return await self._mutate(
            session_id,
            expected_version,
            field_id=field_id,
            action={"tool": "reset_filter", "field_id": field_id, "value": None},
            operation=lambda handle: self.backend.reset_filter(handle, field_id),
        )

    async def close_search_session(self, session_id: str) -> dict[str, Any]:
        session = self._session(session_id)
        async with session.lock:
            await self.backend.close(session.handle)
        self.sessions.pop(session_id, None)
        return {"session_id": session_id, "closed": True}

    async def _mutate(
        self,
        session_id: str,
        expected_version: int | None,
        *,
        field_id: str,
        action: dict[str, Any],
        operation: Callable[[Any], Awaitable[None]],
    ) -> dict[str, Any]:
        session = self._session(session_id)
        async with session.lock:
            self._check_version(session, expected_version)
            before = await self.backend.snapshot(session.handle)
            schema = await self.backend.schema(session.handle)
            conflicts = self._find_way_conflicts(before.active_filters, field_id, action)
            if conflicts:
                covered_field = conflicts[0]
                return await self._skipped_mutation(
                    session_id,
                    session,
                    before,
                    action,
                    reason="location_mode_already_selected",
                    covered_by={
                        "field_id": covered_field,
                        "value": before.active_filters[covered_field],
                    },
                )

            field = self._schema_field(schema, field_id)
            available_options: list[str] | None = None
            if action["tool"] == "select_filter_option":
                available_options = [] if field is None else field.get("options", [])
                if not self._option_available(field_id, action["value"], available_options):
                    return await self._skipped_mutation(
                        session_id,
                        session,
                        before,
                        action,
                        reason="option_unavailable",
                        available_options=available_options,
                    )
                if self._action_applied(action, before.active_filters):
                    return await self._skipped_mutation(
                        session_id,
                        session,
                        before,
                        action,
                        reason="already_applied",
                        available_options=available_options,
                    )

            control = self._control_type(schema, field_id)
            checkpoint_id = f"checkpoint_{uuid.uuid4().hex}"
            checkpoint = Checkpoint(checkpoint_id, before, copy.deepcopy(action))
            session.checkpoints[checkpoint_id] = checkpoint

            try:
                await operation(session.handle)
                after = await self.backend.snapshot(session.handle)
                lost = self._lost_previous_filters(
                    before.active_filters,
                    after.active_filters,
                    field_id,
                    preserve_same_field=(control == "multi_select" and action["tool"] != "reset_filter"),
                )
                if lost:
                    await self.backend.restore(session.handle, before)
                    session.checkpoints.pop(checkpoint_id, None)
                    raise RuntimeError(
                        "操作会丢失之前的筛选条件，已自动恢复：" + "、".join(lost)
                    )
                if not self._action_applied(action, after.active_filters):
                    await self.backend.restore(session.handle, before)
                    session.checkpoints.pop(checkpoint_id, None)
                    return await self._skipped_mutation(
                        session_id,
                        session,
                        before,
                        action,
                        reason=(
                            "page_did_not_retain_option"
                            if action["tool"] == "select_filter_option"
                            else "page_did_not_retain_change"
                        ),
                        available_options=available_options,
                        restored=True,
                    )
            except LookupError:
                # 页面在 schema 读取后动态变化时，将不可用选项转成可继续的跳过响应。
                try:
                    current = await self.backend.snapshot(session.handle)
                except Exception:
                    await self.backend.restore(session.handle, before)
                else:
                    if current.active_filters != before.active_filters:
                        await self.backend.restore(session.handle, before)
                session.checkpoints.pop(checkpoint_id, None)
                refreshed = await self.backend.schema(session.handle)
                refreshed_field = self._schema_field(refreshed, field_id)
                available_options = (
                    [] if refreshed_field is None else refreshed_field.get("options", [])
                )
                return await self._skipped_mutation(
                    session_id,
                    session,
                    before,
                    action,
                    reason="option_unavailable",
                    available_options=available_options,
                )
            except Exception:
                # 如果网页已经发生部分变化，也恢复到工具调用前的稳定状态。
                try:
                    current = await self.backend.snapshot(session.handle)
                except Exception:
                    await self.backend.restore(session.handle, before)
                else:
                    if current.active_filters != before.active_filters:
                        await self.backend.restore(session.handle, before)
                session.checkpoints.pop(checkpoint_id, None)
                raise

            session.version += 1
            result = await self.backend.results(session.handle, 1)
            return {
                "session_id": session_id,
                "applied": True,
                "action": action,
                "checkpoint": checkpoint_id,
                "state_version": session.version,
                "active_filters": after.active_filters,
                "current_url": after.url,
                "has_results": result["has_results"],
                "count_on_page": result["count_on_page"],
            }

    async def _skipped_mutation(
        self,
        session_id: str,
        session: SearchSession,
        snapshot: Any,
        action: dict[str, Any],
        *,
        reason: str,
        available_options: list[str] | None = None,
        covered_by: dict[str, Any] | None = None,
        restored: bool = False,
    ) -> dict[str, Any]:
        result = await self.backend.results(session.handle, 1)
        response: dict[str, Any] = {
            "session_id": session_id,
            "applied": False,
            "skipped": True,
            "state_changed": False,
            "reason": reason,
            "action": action,
            "field_id": action["field_id"],
            "requested_option": action.get("value"),
            "state_version": session.version,
            "active_filters": snapshot.active_filters,
            "current_url": snapshot.url,
            "has_results": result["has_results"],
            "count_on_page": result["count_on_page"],
        }
        if available_options is not None:
            response["available_options"] = available_options
        if covered_by is not None:
            response["covered_by"] = covered_by
        if restored:
            response["restored"] = True
        return response

    def _session(self, session_id: str) -> SearchSession:
        try:
            return self.sessions[session_id]
        except KeyError as error:
            raise ValueError(f"搜索会话不存在或已关闭：{session_id}") from error

    @staticmethod
    def _check_version(session: SearchSession, expected_version: int | None) -> None:
        if expected_version is not None and expected_version != session.version:
            raise RuntimeError(
                f"状态版本冲突：期望 {expected_version}，当前 {session.version}"
            )

    @staticmethod
    def _find_way_conflicts(
        active: dict[str, Any], changed_field: str, action: dict[str, Any]
    ) -> list[str]:
        if action.get("tool") not in {"search_location", "select_filter_option"}:
            return []
        if changed_field not in ZiroomService.FIND_WAY_FIELDS:
            return []
        return [
            field_id
            for field_id in ZiroomService.FIND_WAY_FIELDS
            if field_id != changed_field and field_id in active
        ]

    @staticmethod
    def _schema_field(schema: dict[str, Any], field_id: str) -> dict[str, Any] | None:
        return next(
            (field for field in schema.get("fields", []) if field.get("field_id") == field_id),
            None,
        )

    @staticmethod
    def _option_available(
        field_id: str, wanted: str, available_options: list[str]
    ) -> bool:
        if wanted in available_options:
            return True
        if field_id == "area":
            normalized = lambda value: value.rstrip("市区县")
            return any(normalized(option) == normalized(wanted) for option in available_options)
        return False

    @staticmethod
    def _control_type(schema: dict[str, Any], field_id: str) -> str:
        for field in schema.get("fields", []):
            if field.get("field_id") == field_id:
                return str(field.get("control", ""))
        raise ValueError(f"当前页面没有字段：{field_id}")

    @staticmethod
    def _lost_previous_filters(
        before: dict[str, Any],
        after: dict[str, Any],
        changed_field: str,
        *,
        preserve_same_field: bool,
    ) -> list[str]:
        lost: list[str] = []
        for field_id, previous in before.items():
            if field_id == changed_field:
                if not preserve_same_field:
                    continue
                current = after.get(field_id, [])
                if isinstance(previous, list) and isinstance(current, list):
                    if not set(previous).issubset(set(current)):
                        lost.append(field_id)
                elif previous != current:
                    lost.append(field_id)
                continue
            if after.get(field_id) != previous:
                lost.append(field_id)
        return lost

    @staticmethod
    def _filter_mismatches(
        expected: dict[str, Any], actual: dict[str, Any]
    ) -> list[dict[str, Any]]:
        mismatches: list[dict[str, Any]] = []
        for field_id, wanted in expected.items():
            current = actual.get(field_id)
            matches = current == wanted
            if isinstance(wanted, list) and isinstance(current, list):
                matches = set(wanted).issubset(set(current))
            elif isinstance(wanted, dict) and isinstance(current, dict):
                matches = all(current.get(key) == value for key, value in wanted.items())
            if not matches:
                mismatches.append(
                    {"field_id": field_id, "expected": wanted, "actual": current}
                )
        return mismatches

    @staticmethod
    def _action_applied(action: dict[str, Any], active: dict[str, Any]) -> bool:
        field_id = action["field_id"]
        tool = action["tool"]
        value = action.get("value")
        current = active.get(field_id)
        if tool == "reset_filter":
            return current in (None, "", [], {})
        if tool == "set_filter_range":
            return current == value
        if tool in {"search_location", "select_filter_option", "set_sort"}:
            if value == "不限" or value == "默认排序":
                return current in (None, "", [], {})
            if isinstance(current, list):
                return value in current
            return current == value
        return False
