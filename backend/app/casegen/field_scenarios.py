"""字段、树关系和唯一性。每次只改变一个变量，保留写入前后的对照。"""
from collections.abc import Iterator

from app.casegen.scenario import Example
from app.requirement.field_contracts import field_contract, recap_line


def recap(raw, label, row, checks):
    return Example(f"汇总与正文一致 · {label}", "positive",
                   f"在同一版本中找到正文第 {row} 行。本次沿用该行的记录和操作结果，不重复造数。",
                   {"正文行": row, "核对范围": label},
                   [f"对照原始两处文字，逐项比对{checks}。", "重开正文演练记录，比对汇总涉及的每个状态与实际结果，标出条件差异。"],
                   raw, f"对同一对象，正文和汇总对{checks}的约束一致。")


def _length(raw, field, low, high, unit, extra, tree):
    values = [high-1, high, high+1] if low is None else [0, low-1, low, high, high+1]
    for n in dict.fromkeys(values):
        if low is None and n < 1:
            continue
        fits = (low is None or n >= low) and n <= high
        measure = f"{n} {unit}" if n else "留空"
        sample = f"以单个常用汉字为一个单位，连续输入 {n} 个，核实提交前未被前端截短" if n else "将该字段清空"
        expected = (f"{measure}满足{field}长度约束，不因本项被拒。保存后回读长度仍为 {n}，内容逐字一致。" if fits
                    else f"{field}{measure}不满足{'必填' if not n else '长度'}约束，不得作为有效原值写入。")
        yield Example(f"{field}长度 · {measure}", "boundary",
                      f"固定其他必填项和权限，准备未占用的{field}样本，保留旧值。这组按整字计数，避免空白和组合字符干扰。",
                      {"字段": field, "长度": n, "计量":unit, "符合长度": fits},
                      [f"只改{field}，{sample}，保存并记录实际提交内容。",
                       "重新打开同一对象，比对提交值、落地值与原值，区分拦截、截断和原样写入。"], raw, expected)
    if extra:
        yield Example(f"单独清空{extra}", "negative", f"将{field}设为满足长度的独立值，准备其他必填项。",
                      {"字段":extra,"内容":"空"}, [f"先保存有内容的样本，再仅清空{extra}并提交。",
                       "刷新并按原标识回查实际持久值，排除只在页面上提示。"], raw,
                      f"{extra}必填，空值不得作为有效内容保存。")
    if tree:
        for same in (True, False):
            yield Example(f"{tree}重名 · {'同父' if same else '不同父'}", "negative" if same else "positive",
                          f"准备两个父{tree}甲、乙，在甲下已有符合长度的{tree}名称，保留原标识。",
                          {"对象":tree,"同父":same,"原父":"甲","新父":"甲" if same else "乙"},
                          [f"在{'甲' if same else '乙'}下新建同名{tree}，其他属性不同。",
                           "按父标识和名称分别查找，比较两棵子树的记录数、唯一标识和旧值。"], raw,
                          f"同一父{tree}下不得出现第二个同名{tree}，原记录不能被覆盖。" if same else "",
                          "" if same else f"原文只限制同一父{tree}下的名称。不同父{tree}下能否同名？")


def _mail(raw, field, scope):
    fixture = "在隔离环境现场合成两个不同、格式有效且未使用的地址甲和乙。用独立对象承载，保留写入前记录数。"
    samples = [
        ("留空", "negative", "清空地址，其他必填项保持有效。", "空值不能通过必填校验。"),
        ("格式无效", "negative", "从合法地址甲中去掉域名分隔符，保持非空。", "缺少格式分隔符的地址不能通过格式校验。"),
        ("重复使用", "negative", "先用甲保存第一份，再让第二个对象使用完全相同的甲提交。", "同一地址不能重复建档，甲对应的原记录仍是第一份。"),
        ("不同地址", "positive", "用甲、乙分别保存两份对象，其他唯一标识也分别设置。", "格式有效且地址不同，不得因为重复地址被拦截。"),
        ("并发使用", "idempotency", "用两份不同对象同时提交同一个甲，等待两次提交的最终结果。", "相同地址至多对应一份有效记录，并发不能绕过唯一性。"),
    ]
    for name, kind, action, result in samples:
        yield Example(f"{field} · {scope} · {name}", kind, fixture,
                      {"字段": field, "样本":name,"范围":scope}, [action,
                       "分别按两个对象和地址回查保存结果，记录对应关系、数量和失败原因。确认第一份没有被第二份替换。"],
                      raw, result)


def _hierarchy(raw, field, max_depth):
    for depth in (1, max_depth, max_depth+1):
        within = depth <= max_depth
        setup = ("准备不指定父节点的新对象，其他属性均合规。" if depth == 1 else
                 f"从根节点起建立 {depth-1} 层单链，各层独立命名，记录路径和叶节点标识。")
        action = "保持父节点为空" if depth == 1 else f"在第 {depth-1} 层叶节点下新增一层"
        result = ("父节点可空，根节点不因缺少父节点被拒。" if depth == 1 else
                  f"第 {depth} 层处于允许范围，不因深度被拒。" if within else
                  f"不得产生第 {depth} 层节点，原路径仍能完整回查。")
        yield Example(f"{field} · 第 {depth} 层", "boundary", setup,
                      {"层级": depth,"最大层级": max_depth,"父节点空":depth == 1},
                      [f"{action}并保存，记录新对象标识。","从根重开树，再从新节点反查父标识，逐层核对深度及原路径。"], raw, result)


def _cycle(raw, field):
    for label, parent in (("自己","甲"),("后代","丙")):
        yield Example(f"{field}循环 · 将{label}设为父节点", "negative",
                      f"建立{field}甲、乙、丙，甲为根、乙挂甲、丙挂乙，保存三者的父标识。",
                      {"新父节点":label,"目标":"甲","拟设父节点":parent},
                      [f"编辑甲，尝试把{parent}设为父节点并保存。", "重开甲、乙、丙，按标识回查每条父子关系，以三次向上查询为限。"],
                      raw, f"不得把{parent}设为甲的父节点。甲仍为根，丙经乙能回到甲，不形成循环。")


def field_examples(raw: str, source: str) -> Iterator[Example]:
    rule = field_contract(raw)
    if not rule:
        return
    kind, field, parts = rule
    if row := recap_line(raw, source, rule, field_contract):
        label = {"range":"两端长度、必填项及相邻越界值", "cycle":"自己和后代两种父节点",
                 "mail":"留空、格式及地址重复", "hierarchy":"空父节点和层级上限", "schema":"字段清单"}[kind]
        yield recap(raw, field, row, label)
    elif kind == "schema":
        yield Example(f"{field} · 逐项核对字段和关联", "positive",
                      f"准备两个相互独立的{field}对象甲和乙。用脱敏值区分可写字段，保留只读字段及关联对象的实际标识。",
                      {"对象":field,"字段清单":list(parts)},
                      ["在甲的明细中逐项定位"+"、".join(parts)+"，记录可操作值、只读值和关联目标。",
                       "切到乙，再按甲的原标识重开。比对原始取值和关联标识，避免同名对象、相邻字段串值。"], raw,
                      f"{field}具有所列 {len(parts)} 个字段，逐项可定位到甲自身的值和关联，不混入乙的数据。")
    elif kind == "range":
        yield from _length(raw, field, *parts)
    elif kind == "mail":
        yield from _mail(raw, field, *parts)
    elif kind == "cycle":
        yield from _cycle(raw, field)
    else:
        yield from _hierarchy(raw, field, *parts)
