"""共用触发事件，分别检查状态变更、定时送达、台账和后续复核。"""
import re
from collections.abc import Iterator

from app.casegen.scenario import Example
from app.requirement import observable


def _transition(raw: str, rule: observable.Transition) -> Iterator[Example]:
    event, subject, state = rule.trigger, rule.subject, rule.state
    field = subject + "状态"
    setup = f"准备一条可触发「{event}」的隔离记录和同类对照记录，保存{field}初值。外部事件使用模拟回执。"
    if deadline := re.fullmatch(r"(\w{1,18})未在(\w{1,20})(?:到期|截止)前完成时", event):
        start = (f"将隔离时钟设为{deadline[2]}到期前一刻，保持{deadline[1]}未完成，记录初态。"
                 f"推进时钟跨过到期时刻，保留处理日志。另取已完成的样本对照。")
    else:
        start = (f"只对主样本触发「{event}」所述事件，记录业务标识和模拟回执。"
                 "在相同时间窗口保持对照样本未触发，分别保存触发前后的状态。")
    yield Example(
        f"{event}检查{field}变更", "state_transition", setup,
        {"触发条件": event, "对照": "尚未满足该条件"},
        [start, f"退出当前页面，在独立清单中按标识查询{field}和状态变更记录，同时回查对照样本。"],
        raw, f"{event}，{field}应为「{state}」。核对变更对象与触发记录一致，另记对照样本的实际状态。",
    )
    if rule.delivery:
        day, clock, actor, verb, document = rule.delivery
        yield Example(
            f"{day} {clock} 向{actor}{verb}{document}", "boundary",
            setup + "确认业务时区、演练时钟和模拟接收箱。准备两位收件人，内容使用虚构标识。",
            {"触发条件": event, "日期": day, "时刻": clock, "接收人": actor},
            [f"在目标时刻之前完成触发。{event}，记录应关联的{actor}与{document}，保留发送前快照。",
             f"推进时钟至{day} {clock} 的前一刻、该时刻和后一刻，核对发送任务、接收记录及实际收件人。"],
            raw, f"应在{day} {clock} 向对应{actor}{verb}{document}。区分任务触发和实际收到的时间，记录延迟。",
            f"如果「{event}」的回执晚于 {clock} 才送达，当天如何处理？" if day in ("当天", "当日") else "",
        )
    if rule.note:
        ledger, flag, reviewer = rule.note
        yield Example(
            f"{event}的{ledger}标记与{reviewer}复核", "state_transition", setup,
            {"触发条件": event, "标记": flag, "复核方": reviewer},
            [start, f"以{reviewer}身份从{ledger}独立查询本次记录，核对标识、发生时间、状态与标记。"],
            raw, f"同一记录的{ledger}标记为「{flag}」，可供{reviewer}复核。核对标记未贴到其他记录。",
        )


def _deadlines(raw: str, event: str, state: str, actors: list[tuple]) -> Iterator[Example]:
    setup = f"固定业务月份和时区，准备两份独立演练数据，{event}保留业务标识、各角色权限和初始快照。"
    yield Example(
        f"{event}核对初始状态", "state_transition", setup, {"触发": event},
        [f"使演练记录满足「{event}」，暂不进行后续操作，记录生成时间。",
         "重开详情，按标识核对初始状态及第一条状态变更记录。"],
        raw, f"{event}应进入{state}状态。不得把其他记录的状态带到本条。",
    )
    for actor, optional, _, when, action in actors:
        day = int(when)
        yield Example(
            f"{actor}在 {day} 日前{action}", "boundary",
            setup + f"用已满足前置条件、可由{actor}处理的同月记录。",
            {"处理方": actor, "演练日": day-1, "截止日": day, "动作": action},
            [f"将时钟设为该月 {day-1} 日，按原文身份「{actor}」执行「{action}」，保存操作记录。",
             f"从业务清单独立核对处理对象、参与人、结果和发生时间。用另一份记录在 {day} 日同一时刻对照。"],
            raw, f"{actor}{'可' if optional else '应'}在每月 {day} 日前{action}。按业务时间核对处理结果。",
            f"“{day} 日前”是否包含 {day} 日当天？截止时刻和超期处理如何确定？",
        )


def _recheck(raw: str, event: str, period: str, action: str, record: str) -> Iterator[Example]:
    setup = f"在隔离环境准备一条有{record}的主样本和另一日期的对照样本，保存处理前明细、状态和标识。"
    start = f"完成演练审批。{event}，记录审批标识、通过时间与对应业务日期。"
    yield Example(
        f"{event}重新执行{period}{action}", "state_transition", setup,
        {"触发": event, "目标": period + action, "对照": "另一日期"},
        [start, f"按审批关联日期重新查询{action}运行记录及结果，另查对照日期。"],
        raw, f"{event}须重新执行{period}{action}。按记录时间和对象核对本次判定，不能只看审批结果。",
    )
    yield Example(
        f"{record}的冲销与历史保留", "recovery", setup,
        {"触发": event, "对照": "原" + record},
        [start, f"按原始标识分别在有效清单和历史明细回查{record}，核对关联审批记录。"],
        raw, f"原{record}已冲销，历史痕迹仍可回查。对照原标识和冲销后的有效状态。",
    )


def event_examples(raw: str) -> Iterator[Example]:
    text = observable.compact(raw)
    if observable.invalid_calendar(text):
        return
    if event := observable.transition(text):
        yield from _transition(raw, event)
    elif deadlines := observable.deadlines(text):
        yield from _deadlines(raw, *deadlines)
    elif impact := observable.recheck(text):
        yield from _recheck(raw, *impact.groups())
