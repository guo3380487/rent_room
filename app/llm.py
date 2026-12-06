import json
import logging
from typing import Any

from openai import AsyncOpenAI

from app.config import Settings
from app.domain.models import SearchCriteria

logger = logging.getLogger(__name__)


class RentalLLM:
    """Small OpenAI-compatible client used for intent extraction and grounded summaries."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = (
            AsyncOpenAI(
                api_key=settings.openai_api_key,
                base_url=settings.openai_base_url,
                timeout=settings.openai_timeout_seconds,
            )
            if settings.openai_api_key
            else None
        )

    @property
    def enabled(self) -> bool:
        return self.client is not None

    async def extract_criteria(self, message: str) -> SearchCriteria:
        if not self.client:
            raise RuntimeError("llm_not_configured")
        completion = await self.client.chat.completions.create(
            model=self.settings.openai_model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "system",
                    "content": (
                        "你是租房需求解析器。只把用户明确表达的找房条件转换为 JSON，"
                        "不要补猜。字段为 city,district,keywords,price_min,price_max,rooms,limit,"
                        "source_preference。预算单位人民币/月。source_preference 只能是 all 或 ziroom_only。"
                        "没有明确值的字段设为 null，limit 默认 10。只返回 JSON 对象。"
                    ),
                },
                {"role": "user", "content": message},
            ],
        )
        content = completion.choices[0].message.content or "{}"
        parsed: dict[str, Any] = json.loads(content)
        parsed.setdefault("purpose", "rent")
        parsed.setdefault("limit", 10)
        allowed = set(SearchCriteria.model_fields)
        return SearchCriteria(**{key: value for key, value in parsed.items() if key in allowed})

    async def summarize(self, message: str, criteria: SearchCriteria, listings: list[dict[str, Any]], warnings: list[str]) -> str:
        if not self.client:
            raise RuntimeError("llm_not_configured")
        safe_listings = [
            {key: item.get(key) for key in ("title", "price", "city", "district", "area_sqm", "rooms", "url", "source", "warnings")}
            for item in listings[:10]
        ]
        completion = await self.client.chat.completions.create(
            model=self.settings.openai_model,
            temperature=0.2,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "你是租房 Agent。根据给定搜索结果用中文简明回复。只能引用 JSON 中实际存在的信息，"
                        "不得捏造房源、价格、位置或可租状态。说明来源差异和重要警告；"
                        "若结果为空，明确说没有找到候选并给出一条可行的调整建议。"
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {"request": message, "criteria": criteria.model_dump(exclude_none=True), "listings": safe_listings, "warnings": warnings},
                        ensure_ascii=False,
                    ),
                },
            ],
        )
        return (completion.choices[0].message.content or "").strip()

    async def close(self) -> None:
        if self.client:
            await self.client.close()
