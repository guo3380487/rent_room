"""Browser backends used by the MCP service.

The fake backend makes every tool testable without network access. The
Playwright backend implements the same contract against the live website.
"""

from __future__ import annotations

import asyncio
import copy
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from .models import BackendSnapshot


class BrowserBackend(Protocol):
    async def get_listing_detail(
        self,
        url: str,
        timeout_seconds: int,
        retries: int,
        include_report: bool,
    ) -> dict[str, Any]: ...

    async def open(self, city: str, url: str) -> Any: ...

    async def close(self, handle: Any) -> None: ...

    async def schema(self, handle: Any) -> dict[str, Any]: ...

    async def snapshot(self, handle: Any) -> BackendSnapshot: ...

    async def restore(self, handle: Any, snapshot: BackendSnapshot) -> None: ...

    async def search_location(self, handle: Any, keyword: str) -> None: ...

    async def select_option(self, handle: Any, field_id: str, option: str) -> None: ...

    async def set_range(
        self, handle: Any, field_id: str, minimum: int | None, maximum: int | None
    ) -> None: ...

    async def set_sort(self, handle: Any, option: str) -> None: ...

    async def reset_filter(self, handle: Any, field_id: str) -> None: ...

    async def results(self, handle: Any, limit: int) -> dict[str, Any]: ...


FAKE_FIELDS: dict[str, dict[str, Any]] = {
    "area": {
        "field_id": "area",
        "label": "区域",
        "control": "single_select",
        "options": ["洪山", "武昌", "江汉", "江岸"],
    },
    "metro": {
        "field_id": "metro",
        "label": "地铁",
        "control": "single_select",
        "options": ["1号线", "2号线", "4号线", "8号线"],
    },
    "rental_type": {
        "field_id": "rental_type",
        "label": "类型",
        "control": "single_select",
        "options": ["不限", "合租", "整租"],
    },
    "rent": {
        "field_id": "rent",
        "label": "租金",
        "control": "range",
        "options": [],
    },
    "features": {
        "field_id": "features",
        "label": "特色户型",
        "control": "multi_select",
        "options": ["近地铁", "有电梯", "主卧独卫", "独立阳台", "可养宠物"],
    },
    "direction": {
        "field_id": "direction",
        "label": "房源朝向",
        "control": "single_select",
        "options": ["南", "东", "北", "西"],
    },
    "lease": {
        "field_id": "lease",
        "label": "租期时长",
        "control": "single_select",
        "options": ["不限", "长租1年", "长租1年以上", "可短签"],
    },
    "status": {
        "field_id": "status",
        "label": "房源状态",
        "control": "single_select",
        "options": ["不限", "可立即入住", "可预签", "自如客转租", "可预订"],
    },
    "sort": {
        "field_id": "sort",
        "label": "排序",
        "control": "single_select",
        "options": ["默认排序", "价格", "面积"],
    },
}


@dataclass
class FakeHandle:
    city: str
    base_url: str
    active_filters: dict[str, Any] = field(default_factory=dict)
    closed: bool = False

    @property
    def url(self) -> str:
        flat: dict[str, str] = {}
        for key, value in sorted(self.active_filters.items()):
            if isinstance(value, list):
                flat[key] = ",".join(value)
            elif isinstance(value, dict):
                flat[key] = f"{value.get('min', '')}-{value.get('max', '')}"
            else:
                flat[key] = str(value)
        query = urlencode(flat)
        return f"{self.base_url.split('?')[0]}?{query}" if query else self.base_url


class FakeBackend:
    """Deterministic backend for tool and state-machine tests."""

    async def get_listing_detail(
        self,
        url: str,
        timeout_seconds: int = 30,
        retries: int = 4,
        include_report: bool = True,
    ) -> dict[str, Any]:
        from .detail import validate_listing_url

        normalized_url, listing_id = validate_listing_url(url)
        report = "# 自如房源信息报告\n\n测试详情。" if include_report else None
        return {
            "listing_id": listing_id,
            "url": normalized_url,
            "fetched_at": "2026-08-12T10:00:00+08:00",
            "listing": {
                "listing_id": listing_id,
                "url": normalized_url,
                "title": "测试小区·3居室-南卧",
                "payments": [
                    {
                        "type": "月付",
                        "rent": 1800,
                        "service": 180,
                        "deposit": 1800,
                        "monthly_total": 1980,
                    }
                ],
            },
            "report_markdown": report,
        }

    async def open(self, city: str, url: str) -> FakeHandle:
        return FakeHandle(city=city, base_url=url)

    async def close(self, handle: FakeHandle) -> None:
        handle.closed = True

    async def schema(self, handle: FakeHandle) -> dict[str, Any]:
        self._ensure_open(handle)
        fields = []
        for field_id, definition in FAKE_FIELDS.items():
            item = copy.deepcopy(definition)
            item["selected"] = copy.deepcopy(handle.active_filters.get(field_id))
            fields.append(item)
        fields.insert(
            0,
            {
                "field_id": "location",
                "label": "小区/商圈/地铁站",
                "control": "search",
                "options": [],
                "selected": copy.deepcopy(handle.active_filters.get("location")),
            },
        )
        return {"fields": fields}

    async def snapshot(self, handle: FakeHandle) -> BackendSnapshot:
        self._ensure_open(handle)
        return BackendSnapshot(handle.url, copy.deepcopy(handle.active_filters))

    async def restore(self, handle: FakeHandle, snapshot: BackendSnapshot) -> None:
        self._ensure_open(handle)
        handle.active_filters = copy.deepcopy(snapshot.active_filters)

    async def search_location(self, handle: FakeHandle, keyword: str) -> None:
        self._ensure_open(handle)
        handle.active_filters["location"] = [keyword]

    async def select_option(
        self, handle: FakeHandle, field_id: str, option: str
    ) -> None:
        self._ensure_open(handle)
        if field_id not in FAKE_FIELDS or field_id in {"rent", "sort"}:
            raise ValueError(f"字段不支持选项操作：{field_id}")
        definition = FAKE_FIELDS[field_id]
        if option not in definition["options"]:
            raise ValueError(f"字段 {field_id} 没有选项：{option}")
        if option == "不限":
            handle.active_filters.pop(field_id, None)
        elif definition["control"] == "multi_select":
            selected = handle.active_filters.setdefault(field_id, [])
            if option not in selected:
                selected.append(option)
        else:
            handle.active_filters[field_id] = [option]

    async def set_range(
        self,
        handle: FakeHandle,
        field_id: str,
        minimum: int | None,
        maximum: int | None,
    ) -> None:
        self._ensure_open(handle)
        if field_id != "rent":
            raise ValueError(f"字段不支持范围操作：{field_id}")
        handle.active_filters[field_id] = {"min": minimum, "max": maximum}

    async def set_sort(self, handle: FakeHandle, option: str) -> None:
        self._ensure_open(handle)
        if option not in FAKE_FIELDS["sort"]["options"]:
            raise ValueError(f"没有排序选项：{option}")
        handle.active_filters["sort"] = [option]

    async def reset_filter(self, handle: FakeHandle, field_id: str) -> None:
        self._ensure_open(handle)
        if field_id not in FAKE_FIELDS and field_id != "location":
            raise ValueError(f"未知字段：{field_id}")
        handle.active_filters.pop(field_id, None)

    async def results(self, handle: FakeHandle, limit: int) -> dict[str, Any]:
        self._ensure_open(handle)
        active = handle.active_filters
        features = set(active.get("features", []))
        empty = (
            active.get("location") == ["不存在的地点"]
            or {"近地铁", "可养宠物"}.issubset(features)
        )
        all_items = [] if empty else [
            {"name": "测试花园3居·01卧", "url": "https://example.test/x/1001"},
            {"name": "示例公寓4居·02卧", "url": "https://example.test/x/1002"},
        ]
        return {
            "has_results": bool(all_items),
            "count_on_page": len(all_items),
            "items": all_items[:limit],
            "current_url": handle.url,
        }

    @staticmethod
    def _ensure_open(handle: FakeHandle) -> None:
        if handle.closed:
            raise RuntimeError("搜索会话已经关闭")


@dataclass
class PlaywrightHandle:
    city: str
    context: Any
    page: Any


class PlaywrightBackend:
    """Live Ziroom backend implemented with Playwright."""

    GROUP_FIELDS = {
        "rental_type": "类型",
        "features": "特色户型",
        "promotions": "优惠活动",
        "direction": "房源朝向",
        "lease": "租期时长",
        "status": "房源状态",
    }
    CONTROL_TYPES = {
        "rental_type": "single_select",
        "features": "multi_select",
        "promotions": "multi_select",
        "direction": "single_select",
        "lease": "single_select",
        "status": "single_select",
    }

    def __init__(self, *, headless: bool | None = None, executable_path: str | None = None):
        self.headless = (
            headless
            if headless is not None
            else os.getenv("ZIROOM_HEADLESS", "0").lower() not in {"0", "false", "no"}
        )
        self.executable_path = executable_path or os.getenv("ZIROOM_CHROME_PATH")
        self._playwright = None
        self._browser = None
        self._start_lock = asyncio.Lock()

    async def _ensure_browser(self) -> None:
        if self._browser is not None:
            return
        async with self._start_lock:
            if self._browser is not None:
                return
            from playwright.async_api import async_playwright

            self._playwright = await async_playwright().start()
            launch_args: dict[str, Any] = {"headless": self.headless}
            executable = self.executable_path or self._find_browser()
            if executable:
                launch_args["executable_path"] = executable
            self._browser = await self._playwright.chromium.launch(**launch_args)

    async def get_listing_detail(
        self,
        url: str,
        timeout_seconds: int = 30,
        retries: int = 4,
        include_report: bool = True,
    ) -> dict[str, Any]:
        from .detail import crawl_listing

        await self._ensure_browser()
        context = await self._browser.new_context(viewport={"width": 1440, "height": 900})
        try:
            page = await context.new_page()
            return await crawl_listing(
                page,
                url,
                timeout_seconds=timeout_seconds,
                retries=retries,
                include_report=include_report,
                reference_path=Path(__file__).with_name("assets")
                / "digit-reference.png",
            )
        finally:
            await context.close()

    @staticmethod
    def _find_browser() -> str | None:
        candidates = [
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        ]
        return next((str(path) for path in candidates if path.is_file()), None)

    async def open(self, city: str, url: str) -> PlaywrightHandle:
        await self._ensure_browser()
        context = await self._browser.new_context(viewport={"width": 1440, "height": 900})
        try:
            page = await context.new_page()
            page.set_default_timeout(15_000)
            await self._goto_filters_page(page, self._filters_open_url(url))
            return PlaywrightHandle(city=city, context=context, page=page)
        except Exception:
            await context.close()
            raise

    async def close(self, handle: PlaywrightHandle) -> None:
        await handle.context.close()

    async def shutdown(self) -> None:
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None

    async def schema(self, handle: PlaywrightHandle) -> dict[str, Any]:
        page = handle.page
        fields: list[dict[str, Any]] = [
            {
                "field_id": "location",
                "label": "小区/商圈/地铁站",
                "control": "search",
                "options": [],
                "selected": await page.locator("#Z_search_input").input_value(),
            }
        ]

        find_group = await self._group(page, "找房方式")
        for field_id, name in (("area", "区域"), ("metro", "地铁")):
            option_type = await self._find_way_type(find_group, name)
            fields.append(
                {
                    "field_id": field_id,
                    "label": name,
                    "control": "single_select",
                    "options": await self._link_texts(option_type.locator(".child-opt a.item")),
                    "selected": await self._active_texts(option_type),
                }
            )

        fields.append(
            {
                "field_id": "rent",
                "label": "租金",
                "control": "range",
                "options": await self._group_options(page, "租金"),
                "selected": await self._rent_state(page),
            }
        )

        for field_id, title in self.GROUP_FIELDS.items():
            group = await self._group(page, title)
            fields.append(
                {
                    "field_id": field_id,
                    "label": title,
                    "control": self.CONTROL_TYPES[field_id],
                    "options": await self._link_texts(group.locator("a")),
                    "selected": await self._active_texts(group),
                }
            )

        sort = page.locator(".Z_list-filter")
        fields.append(
            {
                "field_id": "sort",
                "label": "排序",
                "control": "single_select",
                "options": await self._link_texts(sort.locator("a")),
                "selected": await self._active_texts(sort),
            }
        )
        return {"fields": fields}

    async def snapshot(self, handle: PlaywrightHandle) -> BackendSnapshot:
        return BackendSnapshot(handle.page.url, await self._active_filter_map(handle))

    async def restore(self, handle: PlaywrightHandle, snapshot: BackendSnapshot) -> None:
        await self._goto_filters_page(
            handle.page, self._filters_open_url(snapshot.url)
        )

    async def search_location(self, handle: PlaywrightHandle, keyword: str) -> None:
        page = handle.page
        await page.locator("#Z_search_input").fill(keyword)
        await page.wait_for_timeout(800)
        suggestions = page.locator("#Z_search_vague .search_list a")
        for index in range(await suggestions.count()):
            suggestion = suggestions.nth(index)
            if keyword in (await suggestion.inner_text()).strip():
                await self._click_and_wait(page, suggestion)
                return
        await self._click_and_wait(page, page.locator("#Z_search_submit"))

    async def select_option(
        self, handle: PlaywrightHandle, field_id: str, option: str
    ) -> None:
        page = handle.page
        await self._ensure_filters_open(page)
        if field_id in {"area", "metro"}:
            way_name = "区域" if field_id == "area" else "地铁"
            group = await self._group(page, "找房方式")
            option_type = await self._find_way_type(group, way_name)
            await option_type.locator(".opt-name").first.hover()
            link = await self._find_link(
                option_type.locator(".child-opt a.item"),
                option,
                normalized=(field_id == "area"),
            )
            force_click = not await link.is_visible()
        elif field_id in self.GROUP_FIELDS:
            group = await self._group(page, self.GROUP_FIELDS[field_id])
            link = await self._find_link(group.locator("a"), option)
            force_click = not await link.is_visible()
        else:
            raise ValueError(f"字段不支持选项操作：{field_id}")
        await self._click_and_wait(page, link, force=force_click)

    async def set_range(
        self,
        handle: PlaywrightHandle,
        field_id: str,
        minimum: int | None,
        maximum: int | None,
    ) -> None:
        if field_id != "rent":
            raise ValueError(f"字段不支持范围操作：{field_id}")
        group = await self._group(handle.page, "租金")
        await group.locator("input.low").fill("" if minimum is None else str(minimum))
        await group.locator("input.high").fill("" if maximum is None else str(maximum))
        await self._click_and_wait(handle.page, group.locator("input.confirm"))

    async def set_sort(self, handle: PlaywrightHandle, option: str) -> None:
        link = await self._find_link(handle.page.locator(".Z_list-filter a"), option)
        await self._click_and_wait(handle.page, link)

    async def reset_filter(self, handle: PlaywrightHandle, field_id: str) -> None:
        page = handle.page
        if field_id == "location":
            await page.locator("#Z_search_input").fill("")
            await self._click_and_wait(page, page.locator("#Z_search_submit"))
            return
        if field_id == "rent":
            group = await self._group(page, "租金")
        elif field_id in self.GROUP_FIELDS:
            group = await self._group(page, self.GROUP_FIELDS[field_id])
        elif field_id in {"area", "metro"}:
            group = await self._group(page, "找房方式")
            group = await self._find_way_type(group, "区域" if field_id == "area" else "地铁")
        elif field_id == "sort":
            group = page.locator(".Z_list-filter")
        else:
            raise ValueError(f"未知字段：{field_id}")

        try:
            default_link = await self._find_link(group.locator("a"), "不限")
            await self._click_and_wait(
                page, default_link, force=not await default_link.is_visible()
            )
            return
        except LookupError:
            pass

        active = group.locator("a.active")
        while await active.count():
            await self._click_and_wait(page, active.first)
            if field_id in self.GROUP_FIELDS:
                group = await self._group(page, self.GROUP_FIELDS[field_id])
            active = group.locator("a.active")

    async def results(self, handle: PlaywrightHandle, limit: int) -> dict[str, Any]:
        page = handle.page
        try:
            await page.locator(".Z_list").wait_for(state="attached", timeout=10_000)
        except Exception:
            pass
        cards = page.locator(".Z_list-box > .item")
        count = await cards.count()
        items = []
        for index in range(min(count, limit)):
            card = cards.nth(index)
            link = card.locator("h5.title a").first
            if not await link.count():
                continue
            items.append(
                {
                    "name": (await link.inner_text()).strip(),
                    "url": await link.get_attribute("href"),
                }
            )
        return {
            "has_results": count > 0,
            "count_on_page": count,
            "items": items,
            "current_url": page.url,
        }

    async def _active_filter_map(self, handle: PlaywrightHandle) -> dict[str, Any]:
        schema = await self.schema(handle)
        active: dict[str, Any] = {}
        for field in schema["fields"]:
            selected = field.get("selected")
            if selected in (None, "", [], {}):
                continue
            if selected == ["不限"] or selected == ["默认排序"]:
                continue
            if isinstance(selected, dict) and not any(v is not None for v in selected.values()):
                continue
            active[field["field_id"]] = selected
        return active

    async def _rent_state(self, page: Any) -> dict[str, int | None] | list[str]:
        group = await self._group(page, "租金")
        low = await group.locator("input.low").input_value()
        high = await group.locator("input.high").input_value()
        if low or high:
            return {
                "min": int(low) if low.isdigit() else None,
                "max": int(high) if high.isdigit() else None,
            }
        return await self._active_texts(group)

    async def _group_options(self, page: Any, title: str) -> list[str]:
        return await self._link_texts((await self._group(page, title)).locator("a"))

    @staticmethod
    async def _group(page: Any, title: str) -> Any:
        groups = page.locator(".Z_filter li.f-item")
        for index in range(await groups.count()):
            group = groups.nth(index)
            heading = group.locator("strong.title")
            if await heading.count() and (await heading.first.inner_text()).strip() == title:
                return group
        raise LookupError(f"页面上没有筛选字段：{title}")

    @staticmethod
    async def _find_way_type(group: Any, name: str) -> Any:
        types = group.locator(".opt-type")
        for index in range(await types.count()):
            option_type = types.nth(index)
            label = option_type.locator(".opt-name").first
            if (await label.inner_text()).strip() == name:
                return option_type
        raise LookupError(f"页面上没有找房方式：{name}")

    @staticmethod
    async def _link_texts(links: Any) -> list[str]:
        values: list[str] = []
        for index in range(await links.count()):
            text = (await links.nth(index).inner_text()).strip()
            if text and text not in values:
                values.append(text)
        return values

    @staticmethod
    async def _active_texts(container: Any) -> list[str]:
        return await PlaywrightBackend._link_texts(
            container.locator("a.active, .opt-type.active > a.opt-name")
        )

    @staticmethod
    def _normalize(value: str) -> str:
        value = re.sub(r"\s+", "", value)
        return re.sub(r"(?:市|区|县)$", "", value)

    @classmethod
    async def _find_link(cls, links: Any, wanted: str, normalized: bool = False) -> Any:
        expected = cls._normalize(wanted) if normalized else wanted.strip()
        for index in range(await links.count()):
            link = links.nth(index)
            actual = (await link.inner_text()).strip()
            comparable = cls._normalize(actual) if normalized else actual
            if comparable == expected:
                return link
        raise LookupError(f"当前页面没有选项：{wanted}")

    @staticmethod
    def _filters_open_url(url: str) -> str:
        parts = urlsplit(url)
        query = [
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if key != "isOpen"
        ]
        query.append(("isOpen", "1"))
        return urlunsplit(parts._replace(query=urlencode(query)))

    @classmethod
    async def _goto_filters_page(cls, page: Any, url: str) -> None:
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                await page.locator(".Z_filter").wait_for(
                    state="attached", timeout=20_000
                )
                await page.wait_for_timeout(300)
                return
            except Exception as error:
                last_error = error
                if attempt == 0:
                    await page.wait_for_timeout(500)
        assert last_error is not None
        raise last_error

    @classmethod
    async def _ensure_filters_open(cls, page: Any) -> None:
        opened_url = cls._filters_open_url(page.url)
        if opened_url == page.url:
            return
        await cls._goto_filters_page(page, opened_url)

    @classmethod
    async def _click_and_wait(
        cls, page: Any, locator: Any, *, force: bool = False
    ) -> None:
        # 所有筛选链接都在当前 Tab 直接打开其 href。这既支持 display:none 的选项，
        # 也避免点击事件延迟导航时过早读取旧页面。
        href = await locator.get_attribute("href")
        navigable_href = href and not href.lstrip().lower().startswith(
            ("javascript:", "#")
        )
        if navigable_href:
            target = cls._filters_open_url(urljoin(page.url, href))
            await cls._goto_filters_page(page, target)
            return

        previous_url = page.url
        if force:
            await locator.evaluate("element => element.click()")
        else:
            await locator.click()
        try:
            await page.wait_for_url(
                lambda url: str(url) != previous_url,
                wait_until="domcontentloaded",
                timeout=30_000,
            )
        except Exception:
            # 少量站内控件可能只更新当前 DOM，不改变 URL。
            pass
        await cls._ensure_filters_open(page)
        await page.wait_for_timeout(300)
