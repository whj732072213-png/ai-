"""可控时钟、模拟响应和逐笔回查。次数包括首调，重试与人工再提交分开观察。"""
from collections.abc import Iterator
from itertools import accumulate

from app.casegen.scenario import Example
from app.requirement.service_contracts import count, milliseconds, seconds_for, service_claim

_MOCK = ("在隔离环境接入模拟服务，禁用真实模型、渠道扣款和对外通知。使用可推进的单调时钟，"
         "清空本次请求的调用明细、重试队列和历史事件，保留独立对照请求。")
_TIMED = ("在隔离环境接入可控的模拟响应，切断外部调用。使用同一可推进的单调时钟，"
          "保留本次请求的调用明细及时间记录。")


def _timeout(raw, service, amount, unit):
    ms = milliseconds(amount, unit)
    for delta, label, result in [
        (-1, "提前 1 毫秒返回", "未到时限，不应触发这条超时限制。"),
        (0, "恰在时限返回", ""),
        (1, "超过 1 毫秒返回", "已过时限，应按本次调用超时处理。"),
    ]:
        delay = ms + delta
        yield Example(
            f"{service} {amount}{unit}时限 · {label}", "boundary", _TIMED,
            {"调用": service, "时限毫秒": ms, "延迟毫秒": delay},
            [f"读取{service}的生效配置。一次只发一笔有效请求，从本次调用开始计时，模拟服务仅在 {delay} 毫秒时返回。",
             "按请求标识回查首调开始、超时事件和返回时间。将超时与迟到响应、后续尝试分开记录。"],
            raw, f"{service}时限为 {ms} 毫秒。{delay} 毫秒返回时{result}" if result else "",
            "时限恰好届满与响应同时发生时，按什么顺序处理？" if delta == 0 else "",
        )


def _timeout_retry(raw, service, amount, unit, message):
    gap = milliseconds(amount, unit)
    yield Example(
        f"{service}连续超时只重试一次", "recovery", _MOCK,
        {"模拟响应": ["超时", "超时"], "等待毫秒": gap, "重试次数": 1, "总调用次数": 2},
        [f"发起一次{service}，使首调超时。以首次超时被确认的时点为零，在 {gap - 1} 毫秒回查调用明细。",
         f"推进到 {gap} 毫秒，记录第 2 次调用的发起时间，再使它超时。保存原始返回和重试队列。",
         "按同一请求标识核对首调和重试的时间差、实际次数与最终提示，排除用户再次提交。"],
        raw, f"首次超时后等 {amount} {unit}才重试，总计 2 次调用。仍超时则返回“{message}”，不发起第 3 次调用。",
    )


def _retry(raw, service, causes, retries, message, fast=False):
    for cause in causes:
        fault = "服务端 5xx（模拟 503）" if cause.lower().endswith("5xx") else cause
        for recovered in (False, True):
            attempts = 2 if recovered else retries + 1
            responses = [fault, "成功"] if recovered else [fault] * attempts
            ending = "首次重试成功" if recovered else "连续失败"
            effect = ("首次失败后自动重试 1 次，重试成功后停止，不再按持续失败处理。" if recovered
                      else f"首调失败后自动重试 {retries} 次，共 {attempts} 次尝试，仍失败时返回{message}。")
            yield Example(
                f"{service}遇到{fault} · {ending}", "recovery", _MOCK,
                {"响应顺序": responses, "尝试次数": attempts},
                [f"发起一次{service}，按顺序给出{'、'.join(responses)}。不手动再次提交，保留每次尝试的时间和结果。",
                 "推进时钟直到重试队列处理完毕，按同一请求回查首调和重试次数、最终提示与剩余任务，记录总耗时。"],
                raw, effect,
                "快速失败的时限以及长时间挂起的判定起点、终点分别是什么？" if fast and not recovered else "",
            )
    if not fast:
        yield Example(
            f"{service}在重试范围外的错误", "negative", _MOCK,
            {"故障": "服务端收到请求并返回 400，网络正常", "尝试次数": 1},
            [f"发起一次{service}，确认请求已经到达模拟端，直接返回 400，保留原始响应。",
             "不再次点击，推进到重试调度完成，按请求标识回查调用次数和待处理任务。"],
            raw, "该 400 响应不属于列出的重试条件，首调后不自动重试。返回内容另记。",
        )


def _channel(raw, service="渠道调用", retries=None, seconds=None):
    if retries:
        for n in sorted({1, retries}):
            recovered = n < retries
            responses = ["模拟失败"] * n + ["成功" if recovered else "模拟失败"]
            yield Example(
                f"{service}满足幂等条件 · " + ("重试恢复" if recovered else "达到重试上限"), "recovery", _MOCK,
                {"幂等条件": "满足", "响应顺序": responses, "重试间隔秒": seconds, "尝试次数": n + 1},
                [f"选择已满足幂等条件的模拟渠道，记录幂等标识并发起{service}。每次立即按序返回{'、'.join(responses)}。",
                 f"每次失败后先推进至 {seconds * 1000 - 1} 毫秒，再推进 1 毫秒，记录自动重试时间。",
                 "回查渠道请求与排队明细，按业务标识比对间隔、尝试总数和后续任务。另查是否产生重复记录。"],
                raw, f"满足条件时按 {seconds} 秒间隔自动重试 {n} 次，共 {n + 1} 次尝试。" +
                ("成功后应停止重试。" if recovered else "达到重试上限后停止。"),
                "哪些失败类型可触发重试，间隔按上次发出还是收到失败起算？",
            )
    yield Example(
        f"{service}不满足幂等条件", "negative", _MOCK,
        {"幂等条件": "不满足", "尝试次数": 1, "首调": "模拟失败"},
        [f"确认测试渠道不满足幂等要求，只发起一次{service}，模拟首调失败，保持无人工操作。",
         "推进调度时钟，按同一业务标识回查自动重试任务与真实到达模拟端的次数，并核对渠道记录。"],
        raw, "该渠道不得自动重试，只有首调一次。人工重新提交另行记录。",
    )


def _schedule(raw, gaps):
    seconds = list(map(seconds_for, gaps))
    for n, ok in [(1, True), (len(gaps), True), (len(gaps), False)]:
        intervals = seconds[:n]
        prefix = "、".join(str(x) for x in intervals)
        responses = ["失败"] * n + ["成功" if ok else "失败"]
        yield Example(
            f"退款第 {n} 次重试" + ("成功" if ok else "仍失败"), "recovery", _MOCK,
            {"响应顺序": responses, "尝试次数": n + 1, "距上次失败秒": intervals,
             "累计秒": list(accumulate(intervals))},
            [f"提交一笔模拟退款，首调立即失败。各次响应均不引入耗时，依次返回{'、'.join(responses[1:])}。",
             f"依次按 {prefix} 秒间隔推进时钟，每次在到期前 1 毫秒和到期时分别读取重试队列并记录调用时间。",
             "按退款标识回查全部尝试、剩余任务、退款状态、告警和人工处理记录，比对实际间隔和累计时间。"],
            raw, f"应按 {prefix} 秒间隔重试。" +
            ("重试成功后停止，不能按连续失败进入人工处理。" if ok
             else f"共 {n + 1} 次尝试均失败后置为退款失败，发出告警并转人工处理。"),
        )


def _terminal(raw, effects):
    for effect in effects:
        label, initial, step, result = {
            "不重试": ("重试", "同标识无在途任务", "推进一次调度周期，回查重试队列及尝试明细。",
                    "审核不通过后不触发重试，不能留下待重试任务。"),
            "不占用模型调用配额": ("配额", "剩余配额 3 次", "独立回查配额余额与占用明细，检查有无先占后退。",
                          "审核不通过不占用模型调用配额，余额仍为 3 次，不能仅凭净变化判定。"),
            "不写入摘要历史": ("历史", "历史已有一条独立记录", "另开窗口回查摘要历史及写入事件，按标识比对新旧记录。",
                         "审核不通过的本次请求不写入摘要历史。"),
        }[effect]
        yield Example(
            f"安全审核不通过后核对{label}", "negative", _TIMED,
            {"安全审核": "不通过", "初始状态": initial},
            [f"设置{initial}。提交一份无害的合成文本，仅令模拟安全审核返回不通过，保存该请求标识。",
             step + "排除其他请求的影响，保留操作前后记录。"],
            raw, result,
        )


def _performance(raw, population, ratio, amount, unit, timeout):
    limit = milliseconds(amount, unit)
    setup = ("在隔离环境准备两组独立的 100 条合成观测记录，逐条有唯一编号、耗时与超时标记。"
             "只验证统计判定。实际性能另用约定负载实测。")
    question = f"怎样界定“{population}”、统计窗口、耗时起止及超时样本的分母？"
    for n in (int(ratio), int(ratio) - 1):
        result = "满足" if n == int(ratio) else "不满足"
        yield Example(
            f"{population} · {n} 条响应在限时内", "boundary", setup,
            {"样本量": 100, "限时内数量": n, "限时毫秒": limit, "超限数量": 100 - n},
            [f"模拟{population}，把 {n} 条请求的响应耗时设为 {limit} 毫秒，其余 {100 - n} 条设为 {limit + 1} 毫秒。",
             "按编号回查每条耗时，数出小于或等于限时的条数，除以样本总数，独立比对达标比例。"],
            raw, f"{n}/100 条响应耗时不超过 {amount}{unit}，{result}至少 {ratio}% 的要求。", question,
        )
    for n in (int(timeout), int(timeout) + 1):
        result = "满足" if n == int(timeout) else "不满足"
        yield Example(
            f"{population} · {n} 条超时", "boundary", setup,
            {"样本量": 100, "超时数量": n, "未超时数量": 100 - n},
            [f"另取 100 条{population}，将 {n} 条标记为超时，剩余 {100 - n} 条标记为未超时。",
             "回查逐条超时标记和分母，独立统计超时率，单独对照超时率上限，不用耗时达标线代替超时标记。"],
            raw, f"{n} 条超时占 {n}%，{result}超时率不高于 {timeout}% 的要求。", question,
        )


def _examples(raw, target, amount, unit, slow, error):
    ms = milliseconds(amount, unit)
    yield Example(
        f"{target}超过 {amount}{unit}后的提示", "boundary", _MOCK,
        {"时限毫秒": ms, "响应延迟毫秒": ms + 1},
        [f"发起一次调用，模拟{target}响应延时 {ms + 1} 毫秒，记录超时和返回时刻。",
         "按请求标识回查该次用户提示，单独记录协议状态、业务码及出现次数。"],
        raw, f"响应超过 {amount}{unit}时应触发 {slow} 提示。", "提示中的编号对应哪一层状态或文案？",
    )
    for success in (True, False):
        second = "成功" if success else "失败"
        yield Example(
            f"{target}首次失败后重试{second}的提示", "recovery", _MOCK,
            {"尝试次数": 2, "响应顺序": ["失败", second]},
            [f"仅提交一次。模拟首次调用失败，重试返回{second}，全程记录前端状态和提示。",
             "按标识回查两次调用的先后顺序与结果，对照时间线核实中途错误是否向用户暴露及最终展示。"],
            raw, "重试成功时用户侧对首次失败无感知。" if success else f"两次均失败时返回 {error} 提示。",
            "无感知还包含哪些交互和耗时要求？" if success else "提示中的编号对应哪一层状态或文案？",
        )


def service_examples(raw: str) -> Iterator[Example]:
    if not (claim := service_claim(raw)):
        return
    kind, parts = claim
    if kind == "timeout":
        yield from _timeout(raw, *parts)
    elif kind == "timeout_retry":
        yield from _timeout_retry(raw, *parts)
    elif kind == "retry":
        service, causes, retries, message = parts
        yield from _retry(raw, service, causes.split("或"), count(retries), message)
    elif kind == "fast":
        yield from _retry(raw, parts[0], ["服务异常"], count(parts[1]), "明确提示", fast=True)
    elif kind == "channel":
        service, retries, amount, unit = parts
        yield from _channel(raw, service, count(retries), milliseconds(amount, unit) // 1000)
    elif kind == "blocked":
        yield from _channel(raw)
    elif kind == "schedule":
        yield from _schedule(raw, parts)
    elif kind == "terminal":
        yield from _terminal(raw, parts)
    elif kind == "pre":
        subject, check = parts
        yield Example(
            f"{subject}进入模型前的{check}", "positive", _TIMED,
            {"审核": "先暂停再通过", "输入": "演练材料甲"},
            [f"提交合规的{subject}，暂停模拟{check}，检查模型入口此时有无收到相同标识的数据。",
             f"让{check}通过，分别回查审核记录和模拟模型收件时间，按请求标识排列先后顺序。"],
            raw, f"{subject}须先经{check}，进入模型的时间不能早于审核完成。",
        )
    elif kind == "limit":
        message, = parts
        yield Example(
            "越过生成阈值后的终止、提示和再提交", "recovery", _TIMED,
            {"模拟事件": "超过已配置阈值", "再次提交次数": 1},
            ["取得生效的阈值和单位，模拟超过该值，保存生成状态、终止事件和返回的原始提示。",
             "在前端再次提交同一输入，独立回查两次提交，按标识区分人工操作与自动重试。"],
            raw, f"终止本次生成，原样返回“{message}”。前端允许用户重新提交。",
            "阈值的数值、单位和起算点是什么？",
        )
    elif kind == "performance":
        yield from _performance(raw, *parts)
    elif kind == "examples":
        yield from _examples(raw, *parts)
