from app.domain.models import SearchCriteria
from app.domain.normalize import merge_listings, normalize_listing


def test_normalize_sets_source_and_unverified_status():
    listing = normalize_listing({"title": "测试房", "url": "https://example.com/a"}, "web_search", SearchCriteria(city="上海"))
    assert listing.source == "web_search"
    assert listing.verification_status == "availability_unverified"
    assert listing.city is None
    assert "price" in listing.missing_fields


def test_merge_deduplicates_urls_and_prioritizes_first_group():
    criteria = SearchCriteria()
    first = normalize_listing({"title": "A", "url": "https://example.com/a#x"}, "ziroom", criteria)
    duplicate = normalize_listing({"title": "A duplicate", "url": "https://example.com/a"}, "web_search", criteria)
    other = normalize_listing({"title": "B", "url": "https://example.com/b"}, "web_search", criteria)
    result = merge_listings([[first], [duplicate, other]], 10)
    assert [item.title for item in result] == ["A", "B"]
