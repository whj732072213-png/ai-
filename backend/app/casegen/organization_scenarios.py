"""树形关系、稳定标识和历史版本由独立演练清单验证，不推定保存报错文案和生效时刻。"""
from collections.abc import Iterator

from app.casegen.scenario import Example
from app.requirement.organization_claims import field_key, organization_rule


_SETUP = "在隔离环境使用脱敏资料及有相应操作权限的账号。每项使用独立初始副本，记录演练标识与系统实际标识的映射。"
_AS_OF = _SETUP + "可按日推进业务时间并查询指定日期的组织记录。保留变动前清单与申请回执。"


def _tree(raw, entity, *names):
    links = {"华东区": "总部", "华南区": "总部", "宁波组": "华东区", "佛山组": "华南区"}
    yield Example(
        f"{entity}树 · 同级与跨层挂接", "positive", _SETUP, {"父子关系": links},
        ["根据父子清单配置同一有效期的五个单元，独立保存各标识与直接上级的对应关系。",
         "打开组织树，从总部展开两条分支，按实际标识逐级比对同级、上级与下级，收起后重新展开核对。"],
        raw, "按树形呈现，" + "，".join(f"{child}直属{parent}" for child, parent in links.items()) + "。",
    )
    samples = {"编码": "ORG-03", "名称": "宁波组", "上级": "华东区", "负责人": "演练员甲",
               "层级": 3, "成本中心": "CC-03", "生效日期": "2026-05-01", "失效日期": "2026-09-30"}
    record = {name: samples[field_key(name)] for name in names}
    yield Example(
        f"{entity}资料 · 逐项核对{len(record)}个要素", "positive", _SETUP,
        {"单元资料": record, "查询对象": "宁波组", "对照对象": "佛山组", "查询日期": "2026-06-10"},
        ["为不同上级的宁波组、佛山组准备内容可区分的资料，以演练清单留存每项原值。系统分配的字段按实际标识映射。",
         "在查询日期找到宁波组，打开单元资料，逐项回查清单内字段和值。再打开佛山组并切回，复核资料归属。"],
        raw, f"该{entity}包含{'、'.join(names)}，每项均与对应单元的独立清单一致。",
    )


def _unique(raw, subject):
    entity = subject[:-2] or "员工"
    setup = _SETUP + f"先验证一组不同{subject}可正常创建。使用合法格式的演练值，自动分配时由隔离发号器模拟碰撞。"
    yield Example(
        f"{subject} · 不同范围重复使用", "negative", setup,
        {"已建对象": "甲", "申请对象": "乙", "重复编码": "ID-021", "不同范围": ["东区", "南区"]},
        [f"核实东区已有甲使用 ID-021。保持其他字段合法且不重复，在南区尝试用相同{subject}创建乙。",
         f"记录保存结果，按两个对象的标识分别回查。跨两个范围查询 ID-021 实际关联的{entity}，与操作前比对。"],
        raw, f"{subject}全局唯一，ID-021 仍属于甲，乙不能同时使用该值。",
    )
    yield Example(
        f"{subject} · 并发创建", "boundary", setup,
        {"重复编码": "ID-022", "申请对象": ["丙", "丁"], "演练会话": ["A", "B"]},
        [f"全局确认 ID-022 未占用。两个独立会话分别准备创建丙和丁，除{subject}外使用不同的合法资料。",
         "同步放行两次保存，确认实际并发，留存两笔回执。待两笔完成后重新查询各对象和全局关联清单，核对占用数量。"],
        raw, f"并发下{subject}仍全局唯一，最多一个{entity}使用 ID-022。两笔都未成功时须排除环境原因再复验。",
    )


def _scoped_unique(raw: str, field: str, scope: str, action: str = "") -> Iterator[Example]:
    setup = (f"在隔离环境的同一{scope}内准备两条不同的有效记录，每次使用独立样本。"
             f"把演练标记替换为符合{field}格式的未占用值，按独立记录标识回查。")
    attempt = f"并尝试{action}" if action else ""
    rejection = f"应拒绝{action}第二条重复记录，" if action else ""
    yield Example(
        f"同一{scope}重复创建{field}", "negative", setup,
        {"归属": scope + "甲", field: "QA-101", "提交方式": "先后"},
        [f"创建第一条并确认生效，再为第二条使用同一{field}{attempt}，保留两次请求的回执。",
         f"以第一条的{field}在{scope}甲回查全部有效记录，逐一核对记录标识与初始值。"],
        raw, f"同一{scope}内{field}不能重复，{rejection}同一个值 QA-101 最多对应一条有效记录，第一条原值不变。",
        f"其他{scope}能否复用同一个{field}？",
    )
    yield Example(
        f"同一{scope}并发申请同一{field}", "idempotency", setup,
        {"归属": scope + "甲", field: "QA-102", "提交方式": "同时", "独立会话": 2},
        [f"使用两个独立会话同时创建，核实并发提交，两条记录仅{field}取值相同。记录请求时间并核实处理区间确有重叠。",
         f"等待两次处理结束，在{scope}甲按{field}回查有效记录，逐项对照两次回执和实际归属。"],
        raw, f"同一{scope}内同一个{field}最多对应一条有效记录。两次均未受理时另查原因，不能据此判通过。",
    )


def _immutable(raw, subject):
    yield Example(
        f"{subject} · 建立后尝试修改", "negative", _SETUP,
        {"已建对象": "甲", "原编码": "ID-021", "新编码": "ID-023"},
        [f"创建甲并另存实际标识和原{subject} ID-021，确认 ID-023 合法且未占用。",
         f"从支持的维护入口尝试只把{subject}修改成 ID-023，记录可编辑性与保存结果。重开甲并按实际标识回查。"],
        raw, f"创建后{subject}不可修改，甲仍使用原值 ID-021。",
    )


def _dates(raw, kind, entity, *actions):
    version = kind == "version"
    for action in actions:
        before, after = {
            "新建": ("尚无该生效单元", "新单元甲生效"),
            "调整": ("名称为甲", "名称变为乙"),
            "撤销": ("单元甲仍生效", "单元甲已撤销"),
        }[action]
        title = "版本回查" if version else "生效基准"
        yield Example(
            f"{entity}{action} · {title}", "state_transition", _AS_OF,
            {"动作": action, "对象": "U-11", "申请日": "2026-06-02", "生效日期": "2026-06-10",
             "查询日期": ["2026-06-09", "2026-06-10", "2026-06-11"], "变动前": before, "变动后": after},
            [f"6 月 2 日按数据对 U-11 办理{action}，设定生效日期并办完所需手续，保存原始申请。确认生效前状态。",
             "按三个查询日期推进演练时间并保存当日记录。生效日按系统实际生效点读取，不预设具体时刻。",
             "生效后重新查询变动前的历史数据，逐项对照留存结果。"
             + ("再核对本次生成的版本、适用日期与各日查询结果。" if version else "核对实际变动日期和申请上的生效日期。")],
            raw, f"2026-06-10 是本次{action}的生效基准，生效前{before}，生效后{after}。"
            + ("按生效日期生成版本，历史版本查询与该日留存内容一致。" if version else ""),
        )
    if version:
        yield Example(
            f"{entity}版本 · 期间重叠", "negative", _AS_OF,
            {"对象": "U-12", "已有期间": ["2026-05-01", "2026-06-30"],
             "申请期间": ["2026-06-15", "2026-07-31"], "对照日期": "2026-06-20"},
            ["核实同一个单元已有 5 月 1 日至 6 月 30 日的版本，保存版本清单及 6 月 20 日的查询快照。",
             "提交 6 月 15 日至 7 月 31 日的新版本，其他字段均合法。记录保存结果，重开后回查版本清单与对照日期。"],
            raw, "两个期间在 6 月 20 日重叠，保存被拒绝。没有新增该重叠版本，原版本查询内容不变。",
            "两个期间只在同一天相接时，起止日期分别如何计入？",
        )
    else:
        yield Example(
            f"{entity} · 直接修改历史", "negative", _AS_OF,
            {"动作": "直接修改历史", "对象": "U-13", "历史日期": "2026-05-15", "历史名称": "甲", "尝试改为": "丙"},
            ["确认 U-13 的当前名称已生效，回查并留存 5 月 15 日的历史名称甲，确认账号有一般维护权限。",
             "尝试从维护入口直接把该历史记录改为丙，记录可编辑性和操作结果。重新进入并按原日期回查。"],
            raw, "不允许直接修改历史数据，5 月 15 日查询到的名称仍是甲。",
        )


def _revoke(raw, entity):
    data = {"对象": "U-14", "申请日": "2026-06-02", "撤销生效日": "2026-06-10", "历史日期": "2026-05-20"}
    apply = "5 月 20 日保存生效中的 U-14 资料与版本依据。6 月 2 日申请撤销，设定 6 月 10 日生效，办完所需手续。"
    yield Example(
        f"{entity}撤销 · 失效日期", "boundary", _AS_OF, data,
        [apply, "推进至撤销生效后，按实际标识回查该单元失效日期，与申请日期、实际撤销生效日分别比对。"],
        raw, "失效日期为撤销生效日 2026-06-10。",
    )
    yield Example(
        f"{entity}撤销 · 历史保留", "state_transition", _AS_OF, data,
        [apply, "确认撤销生效，再按 5 月 20 日回查 U-14 的历史版本，逐项比对当时的资料与归属。"],
        raw, "2026-06-10 撤销生效后，历史版本仍可查询，5 月 20 日的资料与留存结果一致。",
    )


def organization_examples(raw: str) -> Iterator[Example]:
    if not (rule := organization_rule(raw)):
        return
    entity, *parts = rule.parts
    if rule.kind == "tree":
        yield from _tree(raw, entity, *parts)
    elif rule.kind == "key":
        if parts[0] not in ("", "全局唯一") or parts[1] == "可修改":
            return
        if parts[0]:
            yield from _unique(raw, entity)
        if parts[1]:
            yield from _immutable(raw, entity)
    elif rule.kind == "scoped_rejection":
        yield from _scoped_unique(raw, entity, *parts)
    elif rule.kind == "scoped_key":
        scope, uniqueness, editing = parts
        if uniqueness == "唯一" and editing != "可修改":
            yield from _scoped_unique(raw, entity, scope)
            if editing == "不可修改":
                yield from _immutable(raw, entity)
    elif rule.kind == "revoke" and parts == ["撤销生效日", "保留"]:
        yield from _revoke(raw, entity)
    elif rule.kind in {"dates", "version"} and parts[:2] == ["生效日", "禁止"]:
        yield from _dates(raw, rule.kind, entity, *parts[2:])
