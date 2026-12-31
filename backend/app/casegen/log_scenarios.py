"""从独立标识回查日志存在性、内容和可改动范围。"""
from app.casegen.scenario import Example


def immutable_log(raw, action, log, base_setup):
    setup = base_setup + "只使用可复原的合成日志副本及正常产品入口。若没有对应操作入口，记录限制并保留待核对状态。"
    label = log.removesuffix("日志")
    for change in ("修改", "删除"):
        yield Example(
            f"{action}{log}不可{change}", "negative", setup,
            {"尝试": change, "对象": f"合成{label}记录甲", "对照": f"合成{label}记录乙"},
            [f"保存两条合成记录的编号及完整快照，仅对甲尝试{change}一次，保留界面反馈及实际回执。",
             "重新进入日志页，分别按两条编号回查，逐项比对内容与存在状态，并恢复隔离副本。"],
            raw, f"{log}不可{change}，原记录与对照记录均存在且内容不变。",
        )
