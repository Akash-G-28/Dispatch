from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    database_url: str = "sqlite:///./workflow.db"
    sentry_dsn: str = ""
    github_mcp_url: str = "https://api.githubcopilot.com/mcp/"
    github_token: str = ""
    notion_mcp_url: str = "https://mcp.notion.com/mcp"
    notion_token: str = ""
    slack_mcp_url: str = "https://mcp.slack.com/mcp"
    slack_bot_token: str = ""
    enable_playwright: bool = False
    connector_mode: str = "demo"
    api_key: str = ""
    approval_token_ttl_minutes: int = 1440
    enable_docs: bool | None = None

    @field_validator("enable_docs", mode="before")
    @classmethod
    def empty_enable_docs_as_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def is_local(self) -> bool:
        return self.app_env.lower() in {"local", "dev", "development", "test"}

    @property
    def docs_visible(self) -> bool:
        return self.is_local if self.enable_docs is None else self.enable_docs


@lru_cache
def get_settings() -> Settings:
    return Settings()
