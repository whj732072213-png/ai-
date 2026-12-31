"""合成样本目录。每个模板定义初始字段、中断点、可重放的最终改动，最后一行始终作对照。

字段只来自此处的常量和整型批次号，不将用户原文、外部单号、凭据注入样本。变更模板结构时
增加版本。清理依赖已存清单而不依赖模板生成器，旧版本也能单独回收。
"""
from dataclasses import dataclass, asdict

from app.core.fingerprint import build

VERSION = 1


@dataclass(frozen=True)
class Recipe:
    name: str
    action: str
    steps: tuple[str, str]
    initial: tuple[dict, ...]
    pending: dict[int, dict]
    completed: dict[int, dict]

    def digest(self):
        # 状态迁移会覆盖部分初值，仅核对当前行不足以确认其可还原。
        return build(asdict(self))

    def render(self, batch_id: int, status: str) -> list[dict]:
        if status == "cleaned":
            return []
        if status not in {"ready", "interrupted", "changed"}:
            raise ValueError("无法识别样本状态")
        changes = {"ready": {}, "interrupted": self.pending, "changed": self.completed}[status]
        result = []
        for index, original in enumerate(self.initial):
            fields = {**original, **changes.get(index, {})}
            role = fields.pop("role")
            for key in tuple(fields):
                if key.endswith("_ref") and fields[key]:
                    fields[key] = f"LAB-{batch_id}-{fields[key]}"
            result.append({"id": f"LAB-{batch_id}-{index+1}", "role": role, "fields": fields})
        return result


LABELS = {
    "order_ref": "订单",
    "ticket_ref": "票",
    "state": "状态",
    "inventory": "占用",
    "pool": "库存池",
    "change_count": "处理次数",
    "account": "付款方",
    "price": "原价",
    "new_price": "改签价",
    "received": "已收",
    "refund": "已退",
    "extra": "补差",
    "stage": "付款阶段",
    "balance": "尾款",
    "sailing": "开航状态",
    "identity": "资料",
    "guest_ref": "游客代号",
    "limit": "上限",
    "used": "已分配",
    "free": "可用",
    "candidate_ref": "候选代号",
    "day": "入职日",
    "offset_days": "相对确认日",
    "clock": "模拟时钟",
    "trigger": "触发条件",
    "owner": "归属",
    "next_ref": "新单",
    "original_ref": "原单",
    "receipt": "回执",
    "operator": "经办人",
    "voyage": "航次",
    "offset": "相对时限（秒）",
    "fee": "违约金",
    "deposit": "定金",
    "total": "合计",
    "room": "当前房型",
    "target": "调换目标",
    "entry": "操作入口",
    "profile": "签约价",
    "credit": "授信",
    "funds": "余额",
    "alias": "游客代称",
    "value": "输入值",
}
