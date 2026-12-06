from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class SearchCriteria(BaseModel):
    model_config = ConfigDict(extra="forbid")

    city: str | None = None
    district: str | None = None
    keywords: str | None = None
    purpose: Literal["rent"] = "rent"
    price_min: int | None = Field(default=None, ge=0)
    price_max: int | None = Field(default=None, ge=0)
    rooms: int | None = Field(default=None, ge=0)
    limit: int = Field(default=10, ge=1, le=20)
    source_preference: Literal["all", "ziroom_only"] = "all"


class Listing(BaseModel):
    model_config = ConfigDict(extra="allow")

    title: str | None = None
    price: str | int | float | None = None
    city: str | None = None
    district: str | None = None
    address: str | None = None
    area_sqm: float | None = None
    rooms: int | None = None
    url: HttpUrl | str | None = None
    source: str
    retrieval_method: str
    fetched_at: str
    matched_filters: dict[str, Any] = Field(default_factory=dict)
    verification_status: Literal["page_result", "detail_parsed", "availability_unverified"] = (
        "availability_unverified"
    )
    missing_fields: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)


class ChatRequest(BaseModel):
    message: str = ""
    criteria: SearchCriteria | None = None
    thread_id: str | None = None


class ChatResponse(BaseModel):
    thread_id: str
    message: str
    criteria: SearchCriteria
    listings: list[Listing] = Field(default_factory=list)
    source_status: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    follow_up_questions: list[str] = Field(default_factory=list)
    model_status: dict[str, Any] = Field(default_factory=dict)
