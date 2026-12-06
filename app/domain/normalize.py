from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app.domain.models import Listing, SearchCriteria


def _clean_url(value: Any) -> str | None:
    if not isinstance(value, str) or not value.startswith(("http://", "https://")):
        return None
    parts = urlsplit(value)
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query, ""))


def normalize_listing(raw: dict[str, Any], source: str, criteria: SearchCriteria) -> Listing:
    now = datetime.now(UTC).isoformat()
    known = {
        "title": raw.get("title") or raw.get("name"),
        "price": raw.get("price"),
        "city": raw.get("city"),
        "district": raw.get("district"),
        "address": raw.get("address"),
        "area_sqm": raw.get("area_sqm") or raw.get("area"),
        "rooms": raw.get("rooms"),
        "url": _clean_url(raw.get("url")),
    }
    missing = [key for key in ("title", "price", "city", "area_sqm", "rooms", "url") if not known[key]]
    warnings = list(raw.get("warnings") or [])
    if "url" not in raw or not known["url"]:
        warnings.append("missing_or_invalid_listing_url")
    return Listing(
        **known,
        source=source,
        retrieval_method="browser_site_search" if source == "ziroom" else "web_search",
        fetched_at=str(raw.get("fetched_at") or now),
        matched_filters=raw.get("matched_filters") or criteria.model_dump(exclude_none=True),
        verification_status="page_result" if source == "ziroom" else "availability_unverified",
        missing_fields=missing,
        warnings=warnings,
        raw=raw,
    )


def merge_listings(groups: list[list[Listing]], limit: int) -> list[Listing]:
    merged: list[Listing] = []
    seen: set[str] = set()
    for group in groups:
        for listing in group:
            key = _clean_url(str(listing.url)) if listing.url else None
            key = key or f"{listing.source}:{listing.title}:{listing.price}"
            if key in seen:
                continue
            seen.add(key)
            merged.append(listing)
            if len(merged) >= limit:
                return merged
    return merged
