from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    ziroom_mcp_command: str | None = None
    ziroom_mcp_args: list[str] = Field(default_factory=list)
    ziroom_mcp_cwd: str | None = None
    ziroom_search_timeout_seconds: float = 150.0

    housing_mcp_command: str | None = "python"
    housing_mcp_args: list[str] = Field(default_factory=lambda: ["server.py"])
    housing_mcp_cwd: str | None = None

    min_results_before_fallback: int = 3
    max_web_details: int = 3
    mcp_call_timeout_seconds: float = 45.0
    langgraph_checkpoint_db: str = "./data/checkpoints.sqlite"
    openai_api_key: str | None = None
    openai_base_url: str = "https://d1api.xin/v1"
    openai_model: str = "deepseek-v4.1-flash"
    openai_timeout_seconds: float = 45.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
