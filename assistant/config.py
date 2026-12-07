import sys
from functools import cache
from pathlib import Path

from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).parent.parent


class Settings(BaseSettings):
    """Defaults can be overridden in .env or with environment variables."""

    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", env_ignore_empty=True, extra="ignore", hide_input_in_errors=True
    )

    google_api_key: SecretStr
    gcp_project_id: str

    small_model: str = "gemini-3.5-flash-lite"
    large_model: str = "gemini-4-hydrogen"
    fallback_model: str = "gemini-3.1-flash-lite"
    llm_timeout_seconds: int = 45
    llm_attempts: int = 2

    query_timeout_seconds: int = 30
    query_max_bytes: int = 1_000_000_000
    query_max_rows: int = 200
    min_customers: int = 5
    max_tool_calls: int = 15
    max_failures_in_a_row: int = 3


@cache
def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as e:
        sys.exit(f"Invalid settings. Copy .env.example to .env and fill it in.\n{e}")
