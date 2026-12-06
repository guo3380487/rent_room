from typing import Any, TypedDict

from app.domain.models import Listing, SearchCriteria


class AgentState(TypedDict, total=False):
    message: str
    criteria: SearchCriteria
    thread_id: str
    source_preference: str
    ziroom_results: list[Listing]
    web_results: list[Listing]
    listings: list[Listing]
    source_status: dict[str, Any]
    warnings: list[str]
    response: str
    follow_up_questions: list[str]
    model_status: dict[str, Any]
