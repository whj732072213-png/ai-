"""订单实务对照。原文未明确的金额、收费边界或处理方式均留待核对。"""
from app.fixtures.recipe import Recipe

ORDERS = {
    "refund_rights": Recipe(
        "尾款退款权限与对照",
        "模拟经销商退尾款被拦截",
        ("尝试提交，尚未出款", "经销商尾款模拟拦截，不推定其他角色或定金可以退款"),
        tuple(
            dict(role=label, order_ref=f"O{i}", account=who, stage=stage, state="未申请", refund="0.00")
            for i, (label, who, stage) in enumerate(
                (("受限路径", "经销商", "尾款"), ("不同付款阶段", "经销商", "定金"), ("不同身份对照", "直客", "尾款"))
            )
        ),
        {0: dict(state="核对权限中")},
        {0: dict(state="已拦截，未出款")},
    ),
    "overdue": Recipe(
        "定金超时与违约金边界",
        "模拟到期检查",
        ("晚一秒的订单正在核对完成状态", "标记晚一秒且未完成的订单。等值、扣费档位和金额待核对"),
        tuple(
            dict(
                role=label,
                order_ref=f"O{i}",
                offset=n,
                deposit="20.00",
                state="未完成" if i != 3 else "已完成",
                fee="待核对",
            )
            for i, (label, n) in enumerate((("晚一秒", 1), ("等值", 0), ("早一秒", -1), ("已完成对照", 1)))
        ),
        {0: dict(state="完成状态核对中")},
        {0: dict(state="超时未完成，待核对档位")},
    ),
    "aggregate": Recipe(
        "按航次汇总定金",
        "模拟按航次汇总",
        ("先计入首笔", "同航次两笔等额款分别计入，另一航次不计入本组"),
        (
            dict(role="甲航次汇总", voyage="甲", total="0.00", change_count=0),
            dict(role="首笔", order_ref="OA", voyage="甲", deposit="20.00"),
            dict(role="同额不同单", order_ref="OB", voyage="甲", deposit="20.00"),
            dict(role="他航次对照", order_ref="OC", voyage="乙", deposit="20.00"),
        ),
        {0: dict(total="20.00", change_count=1)},
        {0: dict(total="40.00", change_count=2)},
    ),
    "swap": Recipe(
        "升舱对调与库存占用",
        "模拟两单对调",
        ("已登记目标房型，尚未对调", "两笔订单交换房型，合计占用不变，未选订单保持原值"),
        (
            dict(role="原房型", order_ref="OA", room="甲", target="乙", inventory=1, state="待对调"),
            dict(role="目标房型", order_ref="OB", room="乙", target="甲", inventory=1, state="待对调"),
            dict(role="同房型对照", order_ref="OC", room="甲", target="", inventory=1, state="未选中"),
        ),
        {0: dict(state="待另一单确认")},
        {0: dict(room="乙", state="已对调"), 1: dict(room="甲", state="已对调")},
    ),
    "precision": Recipe(
        "免费票价与四位小数",
        "模拟票价输入检查",
        ("已读取输入值，尚未比对", "区分零价、最小四位数及越界输入。超精度的拒绝或舍入策略待确认"),
        tuple(
            dict(role=label, order_ref=f"O{i}", value=val, state="未处理")
            for i, (label, val) in enumerate(
                (("免费", "0"), ("四位", "0.0001"), ("五位", "0.00001"), ("普通票价对照", "20.00"))
            )
        ),
        {0: dict(state="校验中")},
        {0: dict(state="不收费"), 1: dict(state="四位小数"), 2: dict(state="超出精度，待核对")},
    ),
    "attendance": Recipe(
        "游客核销时间与现场经办人",
        "模拟登记一名游客",
        ("首人登记中，未写入时间和经办人", "只登记首人，同名游客和已经核销的对照不变"),
        (
            dict(role="待接站", guest_ref="GA", alias="同名甲", state="待接站", operator="", clock=""),
            dict(role="同名不同人", guest_ref="GB", alias="同名甲", state="待接站", operator="", clock=""),
            dict(role="已核销对照", guest_ref="GC", alias="乙", state="已核销", operator="现场乙", clock="09:22"),
        ),
        {0: dict(state="登记中")},
        {0: dict(state="已核销", operator="现场甲", clock="09:30")},
    ),
    "approval": Recipe(
        "审批入口与申请状态",
        "模拟核对审批入口",
        ("首单可见性计算中", "仅待审批单显示审批入口，已通过和已驳回仍只查看。本次不执行审批"),
        (
            dict(role="待审批单", order_ref="OA", state="待审批", entry="未加载"),
            dict(role="已通过单", order_ref="OB", state="已通过", entry="未加载"),
            dict(role="已驳回单", order_ref="OC", state="已驳回", entry="未加载"),
            dict(role="已处理对照", order_ref="OD", state="已通过", entry="仅查看"),
        ),
        {0: dict(entry="加载中")},
        {0: dict(entry="可审批"), 1: dict(entry="仅查看"), 2: dict(entry="仅查看")},
    ),
    "distributor": Recipe(
        "代录订单与分销商签约条件",
        "模拟切换分销商",
        ("已切换到乙，等待回填", "从甲换到乙后核对签约价、授信和余额。两个原始账户均不扣款"),
        (
            dict(role="代录单", owner="甲", profile="100.00", credit="50.00", funds="10.00"),
            dict(role="原签约账户", owner="甲", profile="100.00", credit="50.00", funds="10.00"),
            dict(role="目标账户对照", owner="乙", profile="90.00", credit="0.00", funds="60.00"),
        ),
        {0: dict(owner="乙", profile="", credit="", funds="")},
        {0: dict(owner="乙", profile="90.00", credit="0.00", funds="60.00")},
    ),
}
