"""受保护资产判定集中化（B0 决策清单 v3.2 B2/B3/B4）。

保护式 P = `locked OR manual_edited OR status ∈ {approved, rejected}`。
历史上该式语义一致但重复实现 11 处（testpoint/service、casegen/service、requirement_rules、
functional 各一份 `PROTECTED_STATUSES` + 内联判断，routes 还有 2 处死代码）。本模块收敛为唯一定义，
供生成覆盖 / 自动失效 / 恢复资格判定统一引用。

边界（文档化设计，见 docs/04:439、docs/06:2662）：
- 保护只针对「自动重新生成覆盖」与「自动失效」；
- 删除（整链软删）/ 执行 / 导出 / 人工审核 不查保护；
- `needs_review` 是第二档（deferred：不覆盖内容、命中清 stale），不纳入 P；
- 单字段解除（如 locked=False）不等于解除保护——仍按并集 P 判定。
"""
from typing import Any

PROTECTED_STATUSES = frozenset({"approved", "rejected"})
# generated 为历史遗留状态（D7 保留、不新增写入），仍视为可编辑以兼容旧数据
EDITABLE_STATUSES = frozenset({"draft", "generated"})
DEFERRED_STATUSES = frozenset({"needs_review"})


def is_protected(*, locked: Any = None, manual_edited: Any = None, status: Any = None) -> bool:
    """通用判定：任一字段命中即受保护；None 视为未设置（未保护）。"""
    return bool(locked) or bool(manual_edited) or (status in PROTECTED_STATUSES)


def is_protected_obj(obj: Any) -> bool:
    """对象级判定：自动取 review_status（回退 status）与 locked/manual_edited。"""
    status = getattr(obj, "review_status", None)
    if status is None:
        status = getattr(obj, "status", None)
    return is_protected(
        locked=getattr(obj, "locked", None),
        manual_edited=getattr(obj, "manual_edited", None),
        status=status,
    )


def classify(obj: Any) -> tuple[str, str]:
    """三态分类：protected / deferred / editable + 原因（供审计 / 统计 / UI 复用）。"""
    if is_protected_obj(obj):
        return ("protected", "人工锁定/编辑或已通过/驳回")
    status = getattr(obj, "review_status", None)
    if status is None:
        status = getattr(obj, "status", None)
    if status in DEFERRED_STATUSES:
        return ("deferred", "待复核（不覆盖内容，命中清失效）")
    return ("editable", "可编辑/可被重新生成覆盖")
