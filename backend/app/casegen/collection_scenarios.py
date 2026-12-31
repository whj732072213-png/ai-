"""列表与计数器的可复算样本。把展示顺序、真实集合和读写结果分开检查。"""
from collections.abc import Iterator

from app.casegen.scenario import Example


def _page(raw, size, limit):
    setup = (f"准备 {2*limit+1} 条可见记录，标识各异且按已知唯一键稳定排序，保留完整顺序。"
             "翻页期间不增删记录，排除排序和权限变化。")
    for requested in dict.fromkeys((None, max(1,limit-1),limit,limit+1)):
        label = "未传页容量" if requested is None else f"每页申请 {requested} 条"
        real = requested if requested is not None else size
        if real <= limit:
            result = (f"前两页各 {real} 条，依次对应第 1 至 {real} 条、第 {real+1} 至 {2*real} 条记录，"
                      "页间没有重复和遗漏。")
            second = f"再取第二页，按标识与原始顺序中的前 {real*2} 条逐条核对，不能只比总条数。"
        else:
            result = f"单页最多 {limit} 条，本次不能拿到第 {limit+1} 条及之后的记录。"
            second = "记录超限时的实际处理和响应内条数。留存拦截、截到上限等实际行为，不预设提示或状态码。"
        yield Example("分页 · "+label, "boundary", setup, {"每页":requested,"默认":size,"上限":limit,"总数":2*limit+1},
                      [f"开新会话，{label}，读取第一页并另存返回的标识顺序。",second], raw, result)


def _sort(raw, obj, pairs):
    for field, direction in pairs:
        if "时间" in field:
            values = ["2026-03-02 12:00","2026-03-03 12:00","2026-03-01 12:00"]
        elif field.endswith("量"):
            values = [10,102,2]
        else:
            values = ["B2","C3","A1"]
        ids = ["甲","乙","丙"]
        expected = ["乙","甲","丙"] if direction in ("倒序","降序") else ["丙","甲","乙"]
        yield Example(f"{obj}列表 · {field}{direction}", "positive", "按甲、乙、丙顺序建三条可见记录，"
                      f"{field}分别取{'、'.join(map(str, values))}。其余排序选项清空，保留原始记录。",
                      {"字段":field,"方向":direction,"键值":dict(zip(ids,values)),"预期顺序":expected},
                      [f"只启用{field}{direction}，重新取三条记录的标识和实际排序值。",
                       "切走再重新应用同一排序，逐条比对排序值和标识。计数按数值核对，时间统一时区。"],
                      raw, f"从前到后依次为{'、'.join(expected)}，记录不丢失，字段与记录对应。")


def _filter(raw, obj, pairs):
    for field, method in pairs:
        fuzzy = method=="关键词模糊搜索"
        if fuzzy:
            values = ("星河","探索星河之旅","星河笔记","星云日记")
        elif field == "状态":
            values = ("状态甲","状态甲","状态甲","状态乙")
        else:
            values = ("目标甲","目标甲","目标甲","对照乙")
        target, first, second, other = values
        setup = (f"在有权查看三条{obj}的独立会话准备甲、乙、丙，{field}依次为{first}、{second}、{other}。"
                 "用三个独立标识做结果集对照。关系字段使用真实关联标识，状态用两种有效值。")
        yield Example(f"{obj}列表 · 按{field}{method}", "positive", setup,
                      {"字段":field,"方式":method,"查询值":target,"命中":["甲","乙"],"排除":["丙"]},
                      [f"先确认三条均在原集合内。仅对{field}输入「{target}」，执行{method}并遍历全部结果。",
                       "保存命中标识并清除本次条件，重新读取三条原始记录，排除前一查询缓存的影响。"], raw,
                      f"按{field}{method}时命中甲和乙，排除丙，清除条件后三条均可查到。")


def _count(raw, kind, parts):
    if kind == "increment":
        viewer, obj, field = parts
        yield Example(f"{obj} · 阅读一次只增加本篇{field}", "positive",
                      f"在隔离环境准备{obj}甲、乙，{field}分别为 7、21，暂停其他读者活动。使用不增加计数的管理端回查。",
                      {"甲原值":7,"乙原值":21,"甲期望":8,"乙期望":21,"动作":"一次独立阅读"},
                      [f"让一名{viewer}只打开甲的详情一次，确认阅读已发生。记录实际访问对象和时点。",
                       f"通过管理端按两个标识读取最终{field}。分别计算增量，排查同时给列表项计数和一次读取多次入账。"],
                      raw, f"甲的{field}从 7 变为 8，乙保持 21，不能漏记、重复累计、记到另一篇。")
        return
    if kind == "popular":
        field, obj = parts
        yield from _sort(raw,obj,((field,"降序"),))
        return
    if kind == "initial":
        obj, field, initial = parts
        initial = int(initial)
        yield Example(f"新建{obj} · {field}初始值", "boundary", f"准备未被访问的两篇{obj}，仅从不触发阅读的管理端回查。",
                      {"字段":field,"初始值":initial},
                      [f"新建甲和乙，不传{field}，保存后分别按标识取首次持久值。",
                       "修改甲的一个无关字段后保存，再查两条记录，排除渲染时临时填值。"],
                      raw, f"新记录的{field}起始值均为 {initial}，首次回查不能缺值。")
    else:
        (field,) = parts
    for start, target in ([(0,-1),(11,10)] if kind=="nonnegative" else [(initial+4,initial+3)]):
        yield Example(f"{field}不得回退 · {start} 到 {target}", "negative",
                      f"选取{field}为 {start} 的独立样本，暂停其他增量。保存写入前快照和可用的旧版本。",
                      {"原值":start,"拟写值":target,"字段":field},
                      [f"在允许的维护入口尝试回写 {target}，同时检查旧编辑页会否覆盖累计值。无维护入口时记录受阻情况。",
                       "从另一会话重查实际数值和更新记录，对照写入前快照。"], raw,
                      f"{field}落地值不得小于 {start}，不能被回写为 {target}。")


def collection_examples(raw, kind, parts) -> Iterator[Example]:
    if kind == "pagination":
        yield from _page(raw,*parts)
    elif kind == "filter":
        yield from _filter(raw,*parts)
    elif kind == "sort":
        yield from _sort(raw,*parts)
    else:
        yield from _count(raw, kind, parts)
