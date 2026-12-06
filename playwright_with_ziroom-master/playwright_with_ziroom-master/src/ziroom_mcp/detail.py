"""Playwright-based extraction for one Ziroom listing-detail page."""

from __future__ import annotations

import io
import math
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import reduce
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urljoin, urlsplit

from PIL import Image, ImageChops


REFERENCE_ORDER = "3165849720"
CHINA_STANDARD_TIME = timezone(timedelta(hours=8), name="Asia/Shanghai")


def validate_listing_url(url: str) -> tuple[str, str]:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    match = re.fullmatch(r"/x/(\d+)\.html", parsed.path)
    if parsed.scheme not in {"http", "https"} or not host.endswith(".ziroom.com") or not match:
        raise ValueError("URL 必须是自如详情页：https://城市.ziroom.com/x/数字ID.html")
    return url, match.group(1)


def clean_text(value: str | None) -> str:
    return " ".join((value or "").replace("\xa0", " ").split())


def alpha_mask(image: Image.Image) -> Image.Image:
    rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A")
    if alpha.getextrema() == (255, 255):
        gray = rgba.convert("L")
        background = gray.getpixel((0, 0))
        alpha = gray.point(lambda value: abs(value - background))
    box = alpha.getbbox()
    if not box:
        raise RuntimeError("价格数字精灵图中没有可识别的字形")
    return alpha.crop(box).resize((24, 32), Image.Resampling.LANCZOS)


def split_sprite(image: Image.Image) -> list[Image.Image]:
    width, height = image.size
    return [
        alpha_mask(image.crop((round(index * width / 10), 0, round((index + 1) * width / 10), height)))
        for index in range(10)
    ]


class PlaywrightSpriteDecoder:
    def __init__(self, page: Any, styles: Iterable[str], reference_path: Path):
        self.page = page
        self.orders: dict[str, list[str]] = {}
        self.units = self._collect_units(styles)
        reference = Image.open(reference_path)
        self.templates = {
            digit: cell
            for digit, cell in zip(REFERENCE_ORDER, split_sprite(reference), strict=True)
        }

    @staticmethod
    def parse_style(style: str) -> tuple[Decimal, str] | None:
        position = re.search(r"background-position\s*:\s*(-?\d+(?:\.\d+)?)px", style)
        image = re.search(r"background-image\s*:\s*url\(([^)]+)\)", style)
        if not position or not image:
            return None
        return Decimal(position.group(1)).copy_abs(), image.group(1).strip(" '\"")

    @classmethod
    def _collect_units(cls, styles: Iterable[str]) -> dict[str, Decimal]:
        values: dict[str, list[Decimal]] = {}
        for style in styles:
            parsed = cls.parse_style(style)
            if parsed and parsed[0] != 0:
                values.setdefault(parsed[1], []).append(parsed[0])
        units: dict[str, Decimal] = {}
        for url, positions in values.items():
            places = max(max(0, -position.as_tuple().exponent) for position in positions)
            scale = 10**places
            divisor = reduce(math.gcd, [int(position * scale) for position in positions])
            if divisor:
                units[url] = Decimal(divisor) / Decimal(scale)
        return units

    async def _sprite_order(self, raw_url: str) -> list[str]:
        if raw_url in self.orders:
            return self.orders[raw_url]
        response = await self.page.context.request.get(
            urljoin("https://static8.ziroom.com/", raw_url)
        )
        if not response.ok:
            raise RuntimeError(f"价格精灵图下载失败：HTTP {response.status}")
        query_cells = split_sprite(Image.open(io.BytesIO(await response.body())))
        order: list[str] = []
        for cell in query_cells:
            scores = [
                (sum(ImageChops.difference(cell, template).tobytes()), digit)
                for digit, template in self.templates.items()
            ]
            order.append(min(scores)[1])
        if len(set(order)) != 10:
            raise RuntimeError("价格数字识别未形成完整的 0—9 映射")
        self.orders[raw_url] = order
        return order

    async def decode(self, styles: Iterable[str]) -> int | None:
        digits: list[str] = []
        for style in styles:
            parsed = self.parse_style(style)
            if not parsed:
                return None
            position, raw_url = parsed
            unit = self.units.get(raw_url)
            if not unit:
                return None
            index = int((position / unit).to_integral_value())
            if not 0 <= index <= 9:
                return None
            digits.append((await self._sprite_order(raw_url))[index])
        return int("".join(digits)) if digits else None


async def crawl_listing(
    page: Any,
    url: str,
    *,
    timeout_seconds: int = 30,
    retries: int = 4,
    include_report: bool = True,
    reference_path: Path,
) -> dict[str, Any]:
    if not 1 <= timeout_seconds <= 120:
        raise ValueError("timeout_seconds 必须在 1 到 120 之间")
    if not 1 <= retries <= 10:
        raise ValueError("retries 必须在 1 到 10 之间")
    normalized_url, listing_id = validate_listing_url(url)
    timeout_ms = timeout_seconds * 1000
    page.set_default_timeout(timeout_ms)
    last_status: int | None = None
    last_error: Exception | None = None

    for attempt in range(retries):
        try:
            response = await page.goto(
                normalized_url, wait_until="domcontentloaded", timeout=timeout_ms
            )
            last_status = response.status if response else None
            if last_status == 567:
                await page.wait_for_timeout(min(2000 + attempt * 1000, 5000))
                continue
            await page.locator("aside.Z_info_aside").wait_for(state="attached")
            await page.locator("#homedesc").wait_for(state="attached")
            await page.wait_for_timeout(500)
            break
        except Exception as exc:
            last_error = exc
            if attempt + 1 < retries:
                await page.wait_for_timeout(min(500 + attempt * 500, 2000))
    else:
        detail = f"HTTP {last_status}" if last_status is not None else str(last_error)
        raise RuntimeError(f"详情页加载失败（{detail}）；自如可能暂时限流或页面结构已更新")

    raw = await page.evaluate(
        r"""() => {
            const text = (node) => node ? node.textContent.replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim() : '';
            const pairs = (root, labels) => {
                const result = {};
                if (!root) return result;
                for (const item of root.querySelectorAll('li')) {
                    const value = text(item);
                    for (const label of labels) {
                        if (value.startsWith(label)) {
                            result[label] = value.slice(label.length).trim();
                            break;
                        }
                    }
                }
                return result;
            };
            const aside = document.querySelector('aside.Z_info_aside');
            const summary = {};
            for (const dl of aside?.querySelectorAll('dl') || []) {
                const key = text(dl.querySelector('dt'));
                if (key) summary[key] = text(dl.querySelector('dd'));
            }
            const rent = {};
            for (const item of document.querySelectorAll('#rentinfo li')) {
                const key = text(item.querySelector('.info_label'));
                const value = text(item.querySelector('.info_value, .info_value_active'));
                if (key) rent[key] = value;
            }
            return {
                title: text(aside?.querySelector('h1.Z_name')),
                bread: [...document.querySelectorAll('.Z_bread a')].map(text),
                breadText: text(document.querySelector('.Z_bread')),
                community: text(document.querySelector('#villageinfo h3')),
                summary,
                details: pairs(aside, ['位置', '楼层', '电梯', '年代', '门锁', '绿化']),
                sourceText: text(document.querySelector('.house_sourcecode')),
                verificationText: text(document.querySelector('#Z_qrcode')),
                rent,
                equipment: [...new Set([...document.querySelectorAll('#homedesc dl dt')].map(text).filter(Boolean))],
                description: text(document.querySelector('#homedesc .Z_rent_desc')),
                village: pairs(document.querySelector('#villageinfo'), ['建筑年代', '建筑类型', '绿化率', '容积率', '物业公司', '物业电话']),
                roommates: [...document.querySelectorAll('#meetinfo ul.rent_list > li')].map(item => ({
                    rented: item.classList.contains('rented'),
                    paragraphs: [...item.querySelectorAll('p.person')].map(text),
                })),
                payments: [...document.querySelectorAll('#Z_payWay tbody tr')].map(row => {
                    const cells = [...row.querySelectorAll('td')];
                    return {
                        type: text(cells[0]),
                        values: cells.slice(1, 4).map(cell => [...cell.querySelectorAll('.way_num')].map(node => node.getAttribute('style') || '')),
                    };
                }),
                spriteStyles: [...document.querySelectorAll('[style*="background-image"]')].map(node => node.getAttribute('style') || ''),
            };
        }"""
    )

    decoder = PlaywrightSpriteDecoder(page, raw["spriteStyles"], reference_path)
    payments = []
    for row in raw["payments"]:
        if len(row["values"]) < 3:
            continue
        rent, service, deposit = [await decoder.decode(styles) for styles in row["values"]]
        payments.append(
            {
                "type": clean_text(row["type"]),
                "rent": rent,
                "service": service,
                "deposit": deposit,
                "monthly_total": rent + service if rent is not None and service is not None else None,
            }
        )

    bread = [clean_text(value) for value in raw["bread"]]
    district_area = bread[1] if len(bread) > 1 else ""
    district_match = re.match(r"(.+?区)(.*)", district_area)
    source_match = re.search(r"编号\s*([A-Za-z0-9_]+)", raw["sourceText"])
    verification_match = re.search(r"核验编码[：:]\s*(\d+)", raw["verificationText"])
    description = clean_text(raw["description"])
    listing = {
        "listing_id": listing_id,
        "url": normalized_url,
        "title": clean_text(raw["title"]),
        "city": bread[0].removesuffix("租房") if bread else "页面未显示",
        "district": district_match.group(1) if district_match else district_area,
        "area_name": district_match.group(2) if district_match else "",
        "community": clean_text(raw["community"]) or "页面未显示",
        "rental_mode": "合租" if "合租" in clean_text(raw["breadText"]) else "页面未显示",
        "area": raw["summary"].get("使用面积", "页面未显示"),
        "direction": raw["summary"].get("朝向", "页面未显示"),
        "layout": raw["summary"].get("户型", "页面未显示"),
        "floor": raw["summary"].get("楼层", raw["details"].get("楼层", "页面未显示")),
        "elevator": raw["details"].get("电梯", "页面未显示"),
        "metro": raw["details"].get("位置", "页面未显示").removeprefix("小区"),
        "available": raw["rent"].get("可入住日期", "页面未显示"),
        "lease": raw["rent"].get("签约时长", "页面未显示"),
        "source_code": source_match.group(1) if source_match else "页面未显示",
        "verification_code": verification_match.group(1) if verification_match else "页面未显示",
        "payments": payments,
        "equipment": raw["equipment"],
        "description": description,
        "roommates": parse_roommates(raw["roommates"]),
        "village": raw["village"],
        "building_count": _match_group(r"总共有(\d+)栋楼", description),
        "gate_count": _match_group(r"小区有(\d+)个大门", description),
        "facilities": [item for item in ["门禁", "安保", "健身广场", "篮球场", "饮水站", "快递柜", "花园"] if item in description],
    }
    fetched_at = datetime.now(CHINA_STANDARD_TIME)
    return {
        "listing_id": listing_id,
        "url": normalized_url,
        "fetched_at": fetched_at.isoformat(),
        "listing": listing,
        "report_markdown": render_report(listing, fetched_at) if include_report else None,
    }


def _match_group(pattern: str, value: str) -> str | None:
    match = re.search(pattern, value)
    return match.group(1) if match else None


def parse_roommates(items: Iterable[dict[str, Any]]) -> list[dict[str, str]]:
    result = []
    for item in items:
        paragraphs = [clean_text(value) for value in item.get("paragraphs", [])]
        if not paragraphs:
            continue
        room_match = re.search(r"\d+卧", paragraphs[0])
        if not room_match:
            continue
        parts: list[str] = []
        if item.get("rented"):
            stay = re.search(r"入住\d+个月", paragraphs[0])
            if stay:
                parts.append(stay.group(0))
        for detail in paragraphs[1].split() if len(paragraphs) > 1 else []:
            parts.append(f"朝{detail}" if detail in {"东", "南", "西", "北"} else detail)
        result.append({"room": room_match.group(0), "info": "；".join(parts) or "页面未显示"})
    return result


def money(value: int | None, suffix: str = "元") -> str:
    return f"{value}{suffix}" if value is not None else "页面未显示"


def render_report(data: dict[str, Any], fetched_at: datetime) -> str:
    city = data["city"] + ("市" if data["city"] != "页面未显示" and not data["city"].endswith("市") else "")
    location = "".join([city, data["district"], data["area_name"]]) + f"，{data['community']}"
    room_match = re.search(r"(\d+卧)$", data["title"])
    target_room = room_match.group(1) if room_match else data["title"].split("·")[-1]
    lease = data["lease"].replace(" | ", "，")
    elevator = f"有电梯" if data["elevator"] == "有" else f"电梯：{data['elevator']}"
    lines = [
        "# 自如房源信息报告", "", "## 房源概览", "",
        f"- 房源：{data['title']}", f"- 页面：[查看自如房源]({data['url']})",
        f"- 位置：{location}", f"- 租赁方式：{data['rental_mode']}，{data['layout']}中的{target_room}",
        f"- 面积与朝向：{data['area']}，{data['direction']}", f"- 楼层：{data['floor']}层，{elevator}",
        f"- 地铁：{data['metro']}", f"- 入住：{data['available']}，{lease}",
        f"- 房源编号：{data['source_code']}", f"- 核验编码：{data['verification_code']}",
        "", "## 价格", "", "| 付款方式 | 租金 | 服务费 | 押金 | 月均租金及服务费 |", "|---|---:|---:|---:|---:|",
    ]
    for payment in data["payments"]:
        lines.append(f"| {payment['type']} | {money(payment['rent'], '元/月')} | {money(payment['service'], '元/月')} | {money(payment['deposit'])} | {money(payment['monthly_total'], '元/月')} |")
    if not data["payments"]:
        lines.append("| 页面未显示 | 页面未显示 | 页面未显示 | 页面未显示 | 页面未显示 |")
    equipment = "、".join(data["equipment"])
    lines.extend(["", "以上费用未包含水、电、燃气、网络等其他居住费用。", "", "## 房间配置", "", f"页面列出的配置包括：{equipment}。" if equipment else "页面未列出具体配置。"])
    lines.extend(["", "## 室友情况", "", "| 卧室 | 页面信息 |", "|---|---|"])
    lines.extend(f"| {item['room']} | {item['info']} |" for item in data["roommates"])
    if not data["roommates"]:
        lines.append("| 页面未显示 | 页面未显示 |")
    lines.extend(["", "## 小区信息", "", "| 字段 | 信息 |", "|---|---|", f"| 小区 | {data['community']} |"])
    for label in ["建筑年代", "建筑类型", "绿化率", "容积率", "物业公司", "物业电话"]:
        lines.append(f"| {label} | {data['village'].get(label, '页面未显示')} |")
    lines.extend([
        "", "## 看房前建议确认", "", "- 当前租金、服务费和优惠是否仍然有效。",
        "- 水电燃气、网络等费用的具体计价方式。", f"- {data['direction']}卧室的采光、通风、噪声和隔音。",
        "- 当前实际入住人数及室友作息、吸烟和宠物情况。", "- 押金退还、提前退租和转租等合同条款。", "",
        f"> 信息抓取时间：{fetched_at:%Y-%m-%d}。房源价格、状态和室友信息可能随时变化，请以签约时页面及合同为准。", "",
    ])
    return "\n".join(lines)
