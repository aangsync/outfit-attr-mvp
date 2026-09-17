from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        extra="ignore",
    )

    openai_api_key: str = ""
    openai_model: str = "gpt-4.1-mini"
    openai_reasoning_effort: Literal["low", "medium", "high"] = "low"
    openai_timeout_seconds: float = 45.0
    serpapi_api_key: str = ""
    serpapi_timeout_seconds: float = 60.0
    serpapi_monthly_soft_cap: int = 200
    max_image_bytes: int = 8 * 1024 * 1024
    max_image_pixels: int = 25_000_000


def get_settings() -> Settings:
    return Settings()
