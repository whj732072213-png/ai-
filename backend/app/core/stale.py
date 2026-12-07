"""失效原因枚举（B0 决策清单 v3.2 B5/B8/D13）。

stale_reason 唯一权威枚举（0024 迁移后为独立列，B2 起所有失效写入只写列、不再写 meta）。
分类语义：
- 系统自动失效：可批量恢复（D13 白名单），无需人工二次确认；
- 人为失效：禁止自动复活（D2），单条恢复需 confirm+reason+二次确认；
- upstream_invalid：下游级联失效，恢复依赖上游追溯（B6/B7）。
"""
from typing import Final

STALE_REASON_ABSENT: Final = "absent_in_reanalysis"            # 需求重分析缺席
STALE_REASON_RULE_ABSENT: Final = "rule_absent_on_reanalysis"  # 规则版本收尾
STALE_REASON_NOT_REGENERATED: Final = "not_regenerated"        # 生成差异收尾（api 点/用例）
STALE_REASON_MERGED: Final = "requirement_merged"              # 人为：合并
STALE_REASON_SPLIT: Final = "requirement_split"                # 人为：拆分
STALE_REASON_UPSTREAM: Final = "upstream_invalid"              # 下游级联失效

# 系统自动失效（批量恢复白名单，D13）
SYSTEM_STALE_REASONS: Final = frozenset(
    {STALE_REASON_ABSENT, STALE_REASON_RULE_ABSENT, STALE_REASON_NOT_REGENERATED}
)

# 人为失效（D2 禁止自动复活；单条恢复需二次确认）
MANUAL_STALE_REASONS: Final = frozenset({STALE_REASON_MERGED, STALE_REASON_SPLIT})

# 全部合法枚举（写入点校验用）
ALL_STALE_REASONS: Final = SYSTEM_STALE_REASONS | MANUAL_STALE_REASONS | {STALE_REASON_UPSTREAM}
