import pytest

from app.config import Settings
from app.domain.models import SearchCriteria
from app.domain.normalize import normalize_listing
from app.graph.workflow import _filter_budget, build_graph, parse_criteria


class FakeZiroom:
    def __init__(self, results=None, error=None):
        self.results = results or []
        self.error = error

    async def search(self, criteria):
        if self.error:
            raise self.error
        return {"results": self.results}


class FakeHousing:
    def __init__(self, results=None):
        self.results = results or []
        self.calls = 0

    async def search(self, criteria):
        self.calls += 1
        return {"results": self.results}


class BrokenLLM:
    enabled = True

    async def extract_criteria(self, message):
        raise RuntimeError("model unavailable")

    async def summarize(self, *args, **kwargs):
        raise RuntimeError("model unavailable")


@pytest.mark.asyncio
async def test_falls_back_when_ziroom_returns_too_few_results():
    web = FakeHousing([{"title": "候选", "url": "https://example.com/home"}])
    graph = build_graph(FakeZiroom(), web, Settings(min_results_before_fallback=3))
    result = await graph.ainvoke({"criteria": SearchCriteria(city="上海"), "message": ""})
    assert web.calls == 1
    assert result["listings"][0].source == "web_search"


@pytest.mark.asyncio
async def test_asks_city_before_search():
    web = FakeHousing()
    graph = build_graph(FakeZiroom(), web, Settings())
    result = await graph.ainvoke({"message": "想找两室"})
    assert result["follow_up_questions"]
    assert web.calls == 0


def test_parse_basic_chinese_rental_request():
    criteria = parse_criteria("上海浦东两室，预算5000-7000元，近地铁")
    assert criteria.city == "上海"
    assert criteria.district == "浦东"
    assert criteria.price_min == 5000
    assert criteria.price_max == 7000
    assert criteria.rooms == 2


def test_parse_chinese_upper_budget_forms():
    for request in ("上海租房2000元以内", "上海租房预算2000以内", "上海租房不超过2000元"):
        criteria = parse_criteria(request)
        assert criteria.city == "上海"
        assert criteria.price_max == 2000


def test_budget_filter_excludes_over_budget_and_unknown_prices():
    criteria = SearchCriteria(city="上海", price_max=2000)
    candidates = [
        normalize_listing({"title": "符合预算", "price": "1800元/月", "url": "https://example.com/1"}, "web_search", criteria),
        normalize_listing({"title": "超预算", "price": "4860元/月", "url": "https://example.com/2"}, "web_search", criteria),
        normalize_listing({"title": "无价格", "url": "https://example.com/3"}, "web_search", criteria),
    ]
    accepted, over_budget, unverified = _filter_budget(candidates, criteria)
    assert [item.title for item in accepted] == ["符合预算"]
    assert over_budget == 1
    assert unverified == 1


def test_price_parser_does_not_treat_title_ranges_or_area_as_rent():
    from app.graph.workflow import _monthly_rent

    assert _monthly_rent("5000-8000元租房列表") is None
    assert _monthly_rent("64.84㎡ 两室") is None
    assert _monthly_rent("4860元/月") == 4860
    assert _monthly_rent("4860 CNY") == 4860


@pytest.mark.asyncio
async def test_search_results_obey_hard_budget_before_response():
    web = FakeHousing(
        [
            {"title": "预算内", "price": "1800元/月", "url": "https://example.com/within"},
            {"title": "超预算自如整租", "price": "4860元/月", "url": "https://example.com/over"},
            {"title": "价格未解析", "url": "https://example.com/unknown"},
        ]
    )
    graph = build_graph(FakeZiroom(), web, Settings(min_results_before_fallback=3))
    result = await graph.ainvoke({"criteria": SearchCriteria(city="上海", price_max=2000), "message": ""})
    assert [item.title for item in result["listings"]] == ["预算内"]
    assert "web_search_filtered_over_budget:1" in result["warnings"]
    assert "web_search_filtered_unverified_price:1" in result["warnings"]


@pytest.mark.asyncio
async def test_filters_captcha_pages_from_web_results():
    web = FakeHousing(
        [
            {
                "title": "请输验证码",
                "url": "https://example.com/challenge",
                "warnings": ["possible_captcha_or_bot_challenge"],
            },
            {"title": "正常房源", "url": "https://example.com/listing"},
        ]
    )
    graph = build_graph(FakeZiroom(), web, Settings(min_results_before_fallback=3))
    result = await graph.ainvoke({"criteria": SearchCriteria(city="上海"), "message": ""})
    assert len(result["listings"]) == 1
    assert result["listings"][0].title == "正常房源"
    assert "web_search_filtered_access_challenge_pages" in result["warnings"]


@pytest.mark.asyncio
async def test_normalizes_ziroom_name_and_protocol_relative_url():
    ziroom = FakeZiroom(
        [{"name": "自如测试房", "url": "//wh.ziroom.com/x/123.html", "warnings": []}]
    )
    graph = build_graph(ziroom, FakeHousing(), Settings(min_results_before_fallback=1))
    result = await graph.ainvoke({"criteria": SearchCriteria(city="武汉"), "message": ""})
    assert result["listings"][0].title == "自如测试房"
    assert str(result["listings"][0].url) == "https://wh.ziroom.com/x/123.html"


@pytest.mark.asyncio
async def test_model_failure_falls_back_to_rules_without_aborting_search():
    web = FakeHousing([{"title": "候选房", "price": "6000元/月", "url": "https://example.com/flat"}])
    graph = build_graph(FakeZiroom(), web, Settings(), BrokenLLM())
    result = await graph.ainvoke({"message": "上海浦东两室预算5000-7000元"})
    assert result["criteria"].city == "上海"
    assert result["criteria"].rooms == 2
    assert result["listings"]
    assert "llm_criteria_extraction_failed:RuntimeError" in result["warnings"]
    assert result["model_status"]["response_generation"]["ok"] is False
