from functools import lru_cache
from typing import Any
from pydantic import Field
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
    # docs/reviews/2026-12-06 P1-3：执行并发闸（进程内，本地单用户/单目标系统保护；超限 429）
    execution_max_concurrency: int = 1        # 同时 running 的执行上限
    # v1.2 阶段 2：需求一致性分析（docs/plans/21 §9 T2-0~T2-3，默认值待基准校准）
    embedding_batch_size: int = 64            # embed_texts 分批上限（避免单请求过大）
    embedding_version: str = "v1"             # 向量空间版本元数据（同模型+同版本才比较）
    candidate_similarity_threshold: float = 0.85  # 语义候选召回阈值（低于去重 0.9，候选更宽松）
    candidate_top_k: int = 3                  # 每条需求保留的语义候选上限
    candidate_semantic_max_pairs: int = 20000 # 单模块语义成对比较上限（超出该模块跳过并记录，防 O(n²) 失控）
    consistency_judge_batch: int = 10         # LLM 精审每批候选数
    consistency_max_candidates: int = 300     # 单任务精审候选数预算（超出标待处理，不静默丢弃）
    consistency_token_budget: int = 200_000   # 单任务精审 Token 预算（超出停审并标待处理）
    fact_extraction_version: str = "v1"
    # docs/plans/16 Q3：全局大纲确定性注入（默认关；开启后抽取 user 提示追加章节树+术语表，仅作上下文）
    analysis_outline_enabled: bool = False
    analysis_outline_max_chars: int = 800
    # Server-side explicit safe scalar declarations; default deny.
    assertion_diagnostics_safe_fields: list[dict[str, Any]] = Field(default_factory=list)
    request_timeout: float = 30.0
    allow_private_networks: bool = False
    allure_results_dir: str = str(BACKEND_ROOT / "storage" / "allure-results")
    # Web E2E（docs/plans/33/34/35）：证据保留天数（先到先删；清理跳过 active run）
    e2e_artifact_retention_days: int = 30
    # Web E2E 证据根目录（生产默认；沙箱用 ATP_E2E_RUNS_ROOT 指向独立目录，防 run_id 撞目录）
    e2e_runs_root: str = str(BACKEND_ROOT / "storage" / "e2e" / "runs")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
