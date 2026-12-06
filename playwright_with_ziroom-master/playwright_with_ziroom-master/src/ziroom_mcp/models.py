"""Shared models for the Ziroom MCP service."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any


CITY_URLS = {
    "北京": "https://www.ziroom.com/z/?isOpen=1",
    "上海": "https://sh.ziroom.com/z/?isOpen=1",
    "深圳": "https://sz.ziroom.com/z/?isOpen=1",
    "杭州": "https://hz.ziroom.com/z/?isOpen=1",
    "南京": "https://nj.ziroom.com/z/?isOpen=1",
    "成都": "https://cd.ziroom.com/z/?isOpen=1",
    "武汉": "https://wh.ziroom.com/z/?isOpen=1",
    "广州": "https://gz.ziroom.com/z/?isOpen=1",
    "天津": "https://tj.ziroom.com/z/?isOpen=1",
    "苏州": "https://su.ziroom.com/z/?isOpen=1",
}


@dataclass
class BackendSnapshot:
    url: str
    active_filters: dict[str, Any]


@dataclass
class Checkpoint:
    checkpoint_id: str
    snapshot: BackendSnapshot
    action: dict[str, Any]


@dataclass
class SearchSession:
    session_id: str
    city: str
    handle: Any
    version: int = 0
    checkpoints: dict[str, Checkpoint] = field(default_factory=dict)
    rejected_filters: list[dict[str, Any]] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
