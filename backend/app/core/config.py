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
    # docs/plans/16 P3：结构化调用显式输出上限（tokens）；0 = 沿用 provider 默认
    llm_max_output_tokens: int = 0
    secret_key: str = ""
    prompt_version: str = "v1"
    schemathesis_max_examples: int = 30
    analysis_stall_seconds: int = 120
    # docs/plans/16 §3-Q5 实测（2026-12-03）：并发 4 跑 8 块，0 错误/0 429，单调用延迟中位 36.6s
    # 不升反降（并发 2 基线 47.1s），墙钟/块 9.5s vs 26.5s ≈2.8×；无 provider 排队迹象
    analyze_concurrency: int = 4
    # 文档歧义评审分块 LLM 并发（docs/plans/17 阶段四：400 条需求 = 7 块，串行约 6 分钟会超过前端 120s 超时）
    ambiguity_llm_concurrency: int = 4
    # v1.2 阶段 1 T1-6：后台任务治理并发闸（进程内；默认值待基准测试校准）
    background_job_max_concurrency: int = 6   # 同时 running 的后台 AiJob 上限
    llm_global_concurrency: int = 8           # 跨任务全局 LLM 调用信号量
    job_max_retries: int = 2                  # 任务级最大重试次数（幂等创建 retry_count 上限依据）
    # docs/plans/16 Q3：全局大纲确定性注入（默认关；开启后抽取 user 提示追加章节树+术语表，仅作上下文）
    analysis_outline_enabled: bool = False
    analysis_outline_max_chars: int = 800
    request_timeout: float = 30.0
    allow_private_networks: bool = False
    allure_results_dir: str = str(BACKEND_ROOT / "storage" / "allure-results")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
