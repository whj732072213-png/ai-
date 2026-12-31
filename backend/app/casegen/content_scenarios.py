"""发布时序、角色和恢复。对照同一条记录的前后状态及另一会话观察到的结果。"""
from collections.abc import Iterator
from datetime import datetime, timedelta

from app.casegen.collection_scenarios import collection_examples
from app.casegen.field_scenarios import recap
from app.casegen.permission_scenarios import _activity
from app.casegen.scenario import Example
from app.requirement.content_contracts import content_rule
from app.requirement.field_contracts import recap_line
from app.requirement.permission_tables import active_accidents


def _status(raw, kind, parts):
    if kind == "default":
        obj, state = parts
        yield Example(f"新建{obj}不传状态", "positive", "清除表单记忆，准备一份其余字段有效的新记录。",
                      {"对象":obj,"传入状态":False,"预期":state},
                      [f"新建{obj}，不主动指定状态，记录首次保存时的实际参数和新标识。","关闭页面再重开，按原标识回读首次保存记录。"],
                      raw, f"未指定状态时，新建{obj}的首次持久状态为{state}。")
    elif kind == "draft":
        (viewer,) = parts
        yield Example("草稿保存后核对编辑内容和可见范围", "permission",
                      f"准备带唯一标题的草稿和有编辑权的账号，另开独立{viewer}会话。",
                      {"原文标记":"初稿","修改后":"修订稿","对照身份":viewer},
                      ["将正文标记从初稿改为修订稿，保存后关闭并重开编辑页面。",
                       f"在{viewer}窗口按标题查询，再访问对应详情，核对摘要和实际正文。"], raw,
                      f"草稿修改可保存，重开后能读到修订稿。{viewer}不可见草稿的标题及正文。")
    elif kind == "submit":
        state, role=parts
        yield Example("送审后核对草稿、通知和自动发布记录", "state_transition",
                      "准备两条不同草稿甲、乙，记录状态和通知基线，不执行人工发布。",
                      {"送审":"甲","对照":"乙","接收角色":role,"送审后":state},
                      ["仅将甲送审。记录提交标识，从另一会话查询甲的持久状态和后续自动任务结果。",
                       f"由{role}打开实际通知，按对象标识核对是否指向甲，再检查甲、乙的发布记录。"], raw,
                      f"送审后的甲仍为 {state}，{role}收到与甲关联的处理通知。送审不触发甲、乙自动发布。")
    else:
        operation, old, new = {
            "publish":("发布","草稿","已发布"), "archive":("归档","已发布","已归档"),
            "republish":("重新发布","已归档","已发布"),
        }[kind]
        obj = parts[0] if parts else "内容"
        yield Example(f"{obj} · {old}执行{operation}", "state_transition",
                      f"使用有{operation}权限的账号，准备两份处于{old}状态的{obj}甲和乙。保留各自唯一标识。",
                      {"原状态":old,"操作":operation,"目标状态":new,"目标":"甲","对照":"乙"},
                      [f"只对甲执行{operation}，核对实际处理目标和结果，不对乙做变更。",
                       "用另一会话按原标识回读甲、乙，对比持久状态，检查有没有另建同名对象。"], raw,
                      f"甲的原记录从{old}变为{new}，乙保持{old}。")


def _time(raw, kind, parts):
    if kind == "before":
        obj = parts[0]
        start = datetime(2026, 4, 8, 10, 10)
        for delta, word in ((-1,"早一分钟"),(0,"完全相同"),(1,"晚一分钟")):
            publish = start+timedelta(minutes=delta)
            result = ("发布时间早于创建时间，不得以该值生效。"
                      if delta < 0 else f"两者{word}，未早于创建时间，不因这条先后顺序限制被拒。")
            yield Example(f"{obj}发布时间 · 比创建时间{word}", "boundary",
                          f"使用可指定时间的独立{obj}，创建时间固定为 {start:%Y-%m-%d %H:%M}。统一时区和精度，当前时间晚于三个样本。",
                          {"创建时间":start.isoformat(),"发布时间":publish.isoformat()},
                          [f"仅把发布时间设为 {publish:%Y-%m-%d %H:%M}，提交发布，保存实际提交值和处理结果。",
                           "重开原记录，比对创建时间、保存的发布时间和生效记录。特别核对只在界面修正、持久值仍越界的情况。"], raw, result)
        return
    again = kind == "republish_time"
    op = "重新发布" if again else "发布"
    yield Example(f"{op}时按执行时刻写入时间", "state_transition",
                  ("准备有旧发布时间的已归档样本，旧值与本次操作至少相隔一天。" if again else "准备可发布的草稿，清空发布时间。")+
                  "从服务端同一时钟读取操作前后两个时刻，统一时区并按保存精度比较。",
                  {"操作":op,"原发布时间":"前一天" if again else None,"比较":"执行前 ≤ 落地时间 ≤ 执行后"},
                  [f"记录开始时刻，执行{op}，确认操作已经生效后立刻再读一次时钟。",
                   "关闭页面，按原标识读回发布时间，对照两个时刻和旧值。"], raw,
                  f"{op}后落地的发布时间位于操作前后时刻之间，不能保留旧值，不能以页面打开时刻代替。")
    if not again:
        yield Example("显式指定发布时间", "positive",
                      "选择已创建一段时间的草稿，确定一个晚于创建且与当前时间不同的合法值。",
                      {"创建":"前一天 09:00","指定":"前一天 10:30","执行":"当天 12:00"},
                      ["显式填写前一天 10:30 并发布，保留提交值和时区。","按标识重开，统一时区后比对指定值和实际落地时间。"],
                      raw,"指定的合法发布时间应为前一天 10:30，不被发布时系统时钟覆盖。")


def _authorization(raw, source, kind, parts):
    role, actions = parts
    author = kind == "author"
    for action in (("创建草稿","修改草稿","发布") if author else actions):
        positive = author and action!="发布"
        subject = role if author else f"无{role}身份的对照用户"
        fixture, command, yes, no = _activity(action)
        question = ""
        if action=="删除" and any(active_accidents(source)):
            question = f"原文同时有误删叙述，{role}之外能执行删除的是哪种身份，有何例外？"
        yield Example(f"{subject} · {action}权限边界", "permission",
                      f"在隔离环境使用{subject}，核对会话身份，撤去临时授权。"+fixture,
                      {"身份":subject,"操作":action,"限定角色":role},
                      ["保留切换身份前的操作页，核对旧入口和新会话中的实际权限。",command],
                      raw, "" if question else subject+("可执行该操作。"+yes if positive else no),question)


def _visibility(raw, kind, parts):
    if kind == "visibility":
        viewer, obj = parts
        viewer = viewer or "当前阅读身份"
        for state in ("已发布","草稿","已归档"):
            allowed = state=="已发布"
            yield Example(f"{viewer} · 读取{state}{obj}", "permission",
                          f"在同一可读范围内准备三份不同标记的{obj}，分别为草稿、已发布、已归档。使用无管理权的独立阅读会话。",
                          {"状态":state,"对象":obj,"读取身份":viewer},
                          [f"查询{state}样本的唯一标记，检查列表、搜索摘要和总数。",
                           "在新窗口直接打开已知详情地址，检查返回内容和实际展示，排除只隐藏入口。"], raw,
                          f"{state}符合可读状态条件，其他权限满足时能读到相应标记。" if allowed else
                          f"不得读到{state}{obj}的内容，列表、摘要和详情均不能返回其标记。")
    elif kind == "instant":
        (viewer,) = parts
        yield Example(f"发布成功后的第一次{viewer}读取", "state_transition",
                      "准备一份具有唯一正文标记的待发布样本，另开无管理权的可读会话，保留此前访问的旧页面。",
                      {"读者":viewer,"时点":"成功后首次读取","主动清缓存":False},
                      ["有权身份发布，记下成功时刻。立即从阅读会话发起第一次新查询，不等后台刷新，不清缓存。",
                       "打开详情，记录首次返回的原标识、版本和正文标记，再与发布版本比较。"], raw,
                      f"发布成功后{viewer}首次重新读取就能看到该版本，不能依赖手工刷新缓存后才可见。")
    else:
        viewer=parts[0]
        yield Example("归档后前后台分别回查", "permission",
                      f"记录一条已发布样本的标识和正文标记，保留{viewer}已访问的详情地址，另备有权后台会话。",
                      {"操作":"归档","前台":viewer,"后台":"有权查询"},
                      ["归档该对象。由原阅读会话重新查询列表并打开旧详情地址，另开新窗口复查。",
                       "从后台按原标识和标题分别查询，对照原始版本。"],raw,
                      f"归档后{viewer}不可见该内容，有权后台仍能查到同一对象。")


def _retention(raw, kind, parts):
    obj = parts[0]
    if kind == "frozen":
        yield Example(f"归档{obj}不能从旧页修改", "negative",
                      "在已发布时保留编辑窗口，另一会话将同一对象归档。记录原正文和版本。",
                      {"状态":"已归档","原内容":"甲","拟改":"乙"},
                      ["从旧页提交乙，再从归档后的新会话尝试直接修改，均不执行重新发布。",
                       "从后台按标识重开归档对象，核对实际内容和版本记录。"],raw,
                      f"已归档{obj}不能直接改为乙，重新发布前原内容甲仍在。")
        yield Example(f"{obj}重新发布后再修改", "state_transition",
                      "准备已归档样本，使用具备编辑与重新发布权限的账号。",
                      {"顺序":["重新发布","重新读取","修改"]},
                      ["先重新发布，确认同一条记录已脱离归档状态，再打开新页面修改正文。",
                       "重开记录，对照操作先后顺序和最新正文。"],raw,
                      "重新发布后满足此项修改前提，不再因旧归档状态拒绝编辑。")
    elif kind == "soft":
        yield Example(f"删除{obj}后核对原记录是否保留", "recovery",
                      "准备可删除的样本甲和同状态对照乙，保存原始标识、正文摘要与删除标志。使用可核查留存数据的独立环境。",
                      {"删除":"甲","保留":"乙","检查":["删除标记","原始记录","内容摘要"]},
                      ["由有权身份删除甲。记录处理结果，使用含已删除数据的管理视图按原标识回查甲、乙。",
                       "检查留存原记录与删除标记，再比对正文摘要。只能看到普通列表消失时记为证据不足。"],raw,
                      "甲的原记录及数据保留，删除标记生效，不能物理删除。乙的标记和数据不变。")
    elif kind == "hidden":
        for role in parts[1:]:
            restore = role == parts[-1]
            yield Example(f"软删除{obj} · {role}{'恢复' if restore else '不可见'}", "permission",
                          f"使用独立{role}会话，准备软删除的{obj}甲，保留删除前标识、详情链接和唯一标记。",
                          {"身份":role,"原状态":"软删除","操作":"恢复" if restore else "查询"},
                          (["从可恢复对象中定位甲，执行恢复。","关闭窗口，按原标识重查删除标记和原始内容。"] if restore else
                           ["用唯一标记查询标题、摘要和列表，打开删除前的详情地址。","在新会话以相同身份重新读取，核对响应中是否带出甲。"]),
                          raw, f"{role}可以恢复甲，同一标识的对象不再处于软删除状态。" if restore else
                          f"{role}不得从列表、摘要和旧详情读到已软删除的{obj}甲。")
    else:
        for prior in ("草稿","已发布","已归档"):
            yield Example(f"恢复{obj} · 删除前为{prior}", "recovery",
                          f"选取允许删除的{prior}{obj}，记录唯一标识、正文摘要与删除前状态。不支持该前件时记录受阻，不能算通过。",
                          {"删除前":prior,"对象":obj},
                          ["在隔离环境执行删除并确认已删除。由有权身份恢复，再按原标识查询。",
                           "比较原记录和恢复后的状态、正文及标识，检查是否一律重置为默认状态。"],raw,
                          f"恢复后的原{obj}回到{prior}，不得变成其他状态。")


def content_examples(raw: str, source: str) -> Iterator[Example]:
    if not (rule := content_rule(raw)):
        return
    kind, parts = rule
    if kind == "before" and (row := recap_line(raw,source,rule,content_rule)):
        yield recap(raw,parts[0]+"发布时间",row,"早于、相同与晚于创建时间")
    elif kind in {"default","draft","submit","publish","archive","republish"}:
        yield from _status(raw,kind,parts)
    elif kind in {"before","publication_time","republish_time"}:
        yield from _time(raw,kind,parts)
    elif kind in {"author","exclusive"}:
        yield from _authorization(raw,source,kind,parts)
    elif kind in {"visibility","instant","archived"}:
        yield from _visibility(raw,kind,parts)
    elif kind in {"frozen","soft","hidden","restore"}:
        yield from _retention(raw,kind,parts)
    else:
        yield from collection_examples(raw,kind,parts)
