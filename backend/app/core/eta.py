def estimate_eta(elapsed_ms: int, done: int, total: int, stage: str) -> int | None:
    """估算剩余毫秒数。

    - 收尾/完成阶段（persisting、done）返回 0；
    - 样本不足（done<2 且 total>3）返回 None 表示「估算中」；
    - 其余阶段按累计平均线性外推。
    """
    if stage in ("persisting", "done"):
        return 0
    if done <= 0 or total <= 0:
        return None
    if done < 2 and total > 3:
        return None
    return int(elapsed_ms / done * (total - done))
