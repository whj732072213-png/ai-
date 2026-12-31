"""订单、库存和入职的合成样本。仅声明数据，执行与核对分离。"""
from app.fixtures.recipe import Recipe

BASIC = {
    "partial": Recipe(
        "单项退订与库存释放",
        "模拟退一项",
        ("登记申请，尚未释放", "仅首项释放一次，同行与其他订单保持原占用"),
        (
            dict(
                role="申请项",
                order_ref="OA",
                ticket_ref="TA",
                pool="甲",
                state="待审核",
                inventory="已占用",
                change_count=0,
            ),
            dict(
                role="同行未退",
                order_ref="OA",
                ticket_ref="TB",
                pool="甲",
                state="未退",
                inventory="已占用",
                change_count=0,
            ),
            dict(
                role="他单对照",
                order_ref="OB",
                ticket_ref="TC",
                pool="乙",
                state="未退",
                inventory="已占用",
                change_count=0,
            ),
        ),
        {0: dict(state="已审核待释放")},
        {0: dict(state="已退订", inventory="已释放", change_count=1)},
    ),
    "ticket": Recipe(
        "期票兑换与回执",
        "模拟核销回执",
        ("送达中，保留未核销状态", "首票已核销一次，同单未兑换票及他单不变"),
        (
            dict(role="待回执票", order_ref="OA", ticket_ref="TA", state="已兑换未核销", receipt="未到", change_count=0),
            dict(role="同单另一票", order_ref="OA", ticket_ref="TB", state="未兑换", receipt="无", change_count=0),
            dict(role="他单对照", order_ref="OB", ticket_ref="TC", state="已核销", receipt="已到", change_count=1),
        ),
        {0: dict(receipt="送达中")},
        {0: dict(state="已核销", receipt="已到", change_count=1)},
    ),
    "rebook": Recipe(
        "改签价差与原单",
        "模拟改签补差",
        ("高价单已扣，等待改签回执", "对照同价与正负一分，高价补一分，其余未出款"),
        tuple(
            dict(
                role=label,
                order_ref=f"O{i}",
                price="100.00",
                new_price=price,
                state="可改签",
                extra="0.00",
                refund="0.00",
            )
            for i, (label, price) in enumerate(
                (("高价", "100.01"), ("低价", "99.99"), ("同价", "100.00"), ("未改签对照", "100.00"))
            )
        ),
        {0: dict(state="已补差待回执", extra="0.01")},
        {0: dict(state="已改签", extra="0.01"), 1: dict(state="已改签"), 2: dict(state="已改签")},
    ),
    "guest": Recipe(
        "游客资料与开航状态",
        "模拟补全资料",
        ("首位已提交，保存未完成", "只补齐未开航且未取消的一位"),
        tuple(
            dict(role=label, guest_ref=f"G{i}", order_ref=f"O{i}", sailing=sail, state=state, identity="待补全")
            for i, (label, sail, state) in enumerate(
                (
                    ("两项满足", "未开航", "有效"),
                    ("已取消", "未开航", "已取消"),
                    ("已开航", "已开航", "有效"),
                    ("两项均缺", "已开航", "已取消"),
                    ("同名对照", "未开航", "有效"),
                )
            )
        ),
        {0: dict(identity="保存中")},
        {0: dict(identity="已补全")},
    ),
    "payment": Recipe(
        "全款、定金与尾款",
        "模拟补尾款",
        ("定金单待尾款回执", "只对定金单补尾款，核对全款与未付对照"),
        (
            dict(
                role="分段付款",
                order_ref="OA",
                account="经销商",
                price="100.00",
                stage="定金",
                received="20.00",
                balance="80.00",
            ),
            dict(
                role="直客全款",
                order_ref="OB",
                account="直客",
                price="100.00",
                stage="全款",
                received="100.00",
                balance="0.00",
            ),
            dict(
                role="未付对照",
                order_ref="OC",
                account="经销商",
                price="100.00",
                stage="未付",
                received="0.00",
                balance="100.00",
            ),
        ),
        {0: dict(stage="尾款回执中")},
        {0: dict(stage="尾款已付", received="100.00", balance="0.00")},
    ),
    "capacity": Recipe(
        "库存池与合计上限",
        "模拟提交最后一份",
        ("仅登记分配请求", "一处分项增加一份，可用余量归零，独立池不变"),
        (
            dict(role="共享上限与可用量", pool="甲", limit=10, used=9, free=1),
            dict(role="提交分项", pool="甲", used=4, state="原值"),
            dict(role="并发分项", pool="甲", used=5, state="原值"),
            dict(role="独立池对照", pool="乙", limit=10, used=0, free=10),
        ),
        {1: dict(state="提交中")},
        {0: dict(used=10, free=0), 1: dict(used=5, state="已提交")},
    ),
    "onboard": Recipe(
        "入职日期与重复建档",
        "模拟登记一人",
        ("同日登记未完成", "仅同日候选模拟建档，前后日期及他人待登记"),
        tuple(
            dict(role=label, candidate_ref=f"C{i}", day=label, offset_days=n, state="待登记", change_count=0)
            for i, (label, n) in enumerate((("同日", 0), ("前一天", -1), ("后一天", 1), ("其他人对照", 0)))
        ),
        {0: dict(state="登记中")},
        {0: dict(state="已登记", change_count=1)},
    ),
    "sync": Recipe(
        "手动与周期同步",
        "模拟首轮回执",
        ("手动已发，模拟回执未到", "只回填首轮回执，整点与一小时两种候选不发出"),
        (
            dict(role="手动首轮", clock="09:17", trigger="手动", receipt="待触发", change_count=0),
            dict(role="整点候选", clock="10:00", trigger="整点", receipt="未触发", change_count=0),
            dict(role="满一小时", clock="10:17", trigger="一小时", receipt="未触发", change_count=0),
            dict(role="未发对照", clock="09:17", trigger="其他批次", receipt="未触发", change_count=0),
        ),
        {0: dict(receipt="待回执")},
        {0: dict(receipt="已到", change_count=1)},
    ),
    "transfer": Recipe(
        "批量换单与归属",
        "按归属模拟换单",
        ("第一笔旧单已取消，新单未生成", "按归属生成两笔新单，未选原单不变"),
        tuple(
            dict(role=label, original_ref=f"O{i}", next_ref="", owner=who, state="原单有效")
            for i, (label, who) in enumerate((("选中甲", "甲"), ("选中乙", "乙"), ("未选对照", "丙")))
        ),
        {0: dict(state="旧单已取消")},
        {0: dict(next_ref="NA", state="新单有效"), 1: dict(next_ref="NB", state="新单有效")},
    ),
}
