from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ATP_", env_file=".env", extra="ignore")

    database_url: str = f"sqlite:///{BACKEND_ROOT / 'storage' / 'autotest.db'}"
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    llm_temperature: float = 0.0
    llm_max_retries: int = 2
    llm_timeout: float = 120.0
    llm_embedding_model: str = ""
    embedding_dup_threshold: float = 0.9
    secret_key: str = ""
    prompt_version: str = "v1"
    schemathesis_max_examples: int = 30
    analysis_stall_seconds: int = 120
    analyze_concurrency: int = 2
    request_timeout: float = 30.0
    allow_private_networks: bool = False
    allure_results_dir: str = str(BACKEND_ROOT / "storage" / "allure-results")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
