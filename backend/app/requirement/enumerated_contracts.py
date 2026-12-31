"""可核查的单项、顺序、数量和取值集合。只按原文明确的语义解释分隔符。"""
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.application_claims import SMALL_COUNT, number
from app.requirement.source_scope import compact


class ListRule(NamedTuple):
    kind: str
    subject: str
    members: tuple[str, ...]
    blocked_action: str = ""
    prompt_missing: bool = False
    event: str = ""

    @property
    def context(self) -> str:
        return f"{self.event}{self.subject}时" if self.event else self.subject

    def setting(self) -> tuple[str, tuple]:
        if self.kind in _SET_LABELS:
            return self.subject + _SET_LABELS[self.kind], tuple(sorted(self.members))
        if self.kind in ("assignment", "required", "optional"):
            # 支持的方式与需要填写的字段可以在别处继续补充。
            flags = (self.blocked_action, self.prompt_missing) if self.blocked_action else ()
            return self.context + "的" + "、".join(sorted(self.members)), (self.kind, *flags)
        if self.kind == "layout":
            return self.subject + "自上而下的展示顺序", self.members
        if self.kind == "degrade":
            # 列出的依赖未必穷尽全部服务。更换例举顺序不构成冲突。
            return self.subject + "的" + "、".join(sorted(self.members)) + "不可用时", ("降级", "统一失败提示")
        return self.subject + "传非法值时", ("模式错误",)


_LAYOUT = re.compile(
    r"([\u4e00-\u9fff]{0,12}(?:页面|界面|页|面板|表单|报表))(?:由上至下|从上到下|自上而下|从上至下)"
    rf"(?:依次)?(?:为|是|展示|显示)([\u4e00-\u9fff、]{{3,118}}?)(?:共?({SMALL_COUNT})部分)?"
    r"(?:,交互细节如下)?"
)
_DEPENDENCY = re.compile(
    r"([\u4e00-\u9fff]{0,10}(?:模块|系统|平台|应用))依赖(?:于)?([\u4e00-\u9fff、]{3,118}),"
    r"任一(?:依赖|服务)(?:不可用|不可访问)时,?(?:本?模块|系统|平台|应用)?进入降级状态[,并]返回统一失败提示"
)
_SAMPLE = r"(?:空文本|空字符串|纯空格|全空格|[1-9][0-9]{0,5}个?字符)"
_BOUNDARIES = re.compile(
    rf"(?:校验(?:层面|方面),)?({_SAMPLE}(?:、{_SAMPLE}){{1,9}})({SMALL_COUNT})类边界输入分别返回预期结果,"
    r"((?:摘要)?模式)传(?:入)?非法值时返回模式错误"
)
_UNSAFE = re.compile(
    r"若|如果|除非|仅|或|任一|至少|条件|暂|尚|可能|可选|预计|计划|示例|后续|以下|如需|"
    r"不|未|待定|禁|可否|是否|参考|建议|备选|原先|旧版|应当|其余|其他|等$|部分$"
)
_SET_LABELS = {"values": "的限定取值", "result": "的结果类型", "source": "的来源", "categories": "的分类"}
_VALUES = r"(?P<names>[\u4e00-\u9fff、]{3,142}?)"
_COUNT = rf"(?P<count>{SMALL_COUNT})"
_CATALOG = {
    "values": re.compile(
        rf"(?P<subject>[\u4e00-\u9fff]{{0,12}}(?:方式|范围|状态|类型|模式|等级|级别|类别|权限|角色|渠道|选项|来源))"
        rf"的?取值(?:限定为|仅限于|限制为){_COUNT}[种类]:{_VALUES}"
    ),
    "result": re.compile(
        rf"(?P<subject>[\u4e00-\u9fff]{{0,12}}(?:审批|审核|复核|评审|验证|校验|核验|匹配))"
        rf"(?:共有|有){_COUNT}[种类]结果:{_VALUES}"
    ),
    "source": re.compile(
        rf"(?P<subject>[\u4e00-\u9fff]{{1,12}}(?:数据|明细|记录))来自{_VALUES}{_COUNT}种来源"
    ),
    "assignment": re.compile(
        rf"(?P<subject>(?:审批|审核|复核|负责|经办|处理)人)支持{_COUNT}种指定方式:{_VALUES}"
    ),
    "categories": re.compile(
        rf"(?P<subject>[\u4e00-\u9fff]{{1,10}}类型|离职|调动|补偿|请假|加班)分为{_VALUES}{_COUNT}类"
        r"(?:,不同类型对应不同的(?:补偿计算与流程节点|补偿方式与计算倍数))?"
    ),
}
_REQUIRED = re.compile(
    rf"([\u4e00-\u9fff]{{1,12}}(?:申请|登记|申请单|表单))(?:需|需要|必须|须)填写{_VALUES}"
)
_FIELD = re.compile(
    r"[\u4e00-\u9fff]{0,10}(?:单元|岗位|日期|时间|部门|金额|姓名|原因|事由|说明|人|编号|工号|地点|地址|数量|名称|类型|电话|邮箱|方式|类别|号码|备注|标题|用途)"
)
_FORM = r"(?:(?P<event>提交|保存)(?P<form>[\u4e00-\u9fff]{1,14})时,)?"
_BLOCK = r"(?:时|则),?(?:禁止|不得|拒绝|不允许)(?P<action>提交|保存)(?P<prompt>并提示缺失字段)?"
_MANY_REQUIRED = re.compile(
    _FORM + _VALUES + r"(?:均为|皆为|都是|均是)必填(?:项|字段)?"
    rf"(?:[,;]任一(?:项|个字段)?(?:为空|留空|未填){_BLOCK})?"
)
_ONE_REQUIRED = re.compile(
    _FORM + r"(?P<names>[\u4e00-\u9fff]{2,18})(?:不能为空|不得为空|为必填项)"
    rf"[,;](?:留空|为空|未填){_BLOCK}"
)
_OPTIONAL = re.compile(_FORM + r"(?P<names>[\u4e00-\u9fff]{2,18})(?:允许|可以)(?:留空|为空)")
_QUALIFIER = re.compile(
    r"除外|只|尚|无需|^(?:无|非|当|原有|旧|以往|先前|之前|曾|过去|历史|草稿|特殊)|"
    r"提交|保存|必填|情形|情况下|阶段|状态下|允许|若|时(?!间)"
)
_UNCLEAR = re.compile(
    r"例如|比如|示范|也许|可以|假设|取消|下期|未来|原来|拟定|现状|现有|旧系统|目前|当前|反馈|待确认|[和与]"
    r"|^(?:但|无须|无需|还需|须|需|并且|除|如|然后)|等项?$"
)
_NEGATIVE_NAMES = {"不通过", "未通过", "未提交", "未生效", "未支付", "未完成", "合同到期不续签", "不合格", "未匹配"}


def _catalog_member(name: str) -> bool:
    if name in _NEGATIVE_NAMES:
        return True
    return 1 <= len(name) <= 18 and not _UNSAFE.search(name) and not _UNCLEAR.search(name)


def _form_fields(text: str) -> ListRule | None:
    m = _MANY_REQUIRED.fullmatch(text) or _ONE_REQUIRED.fullmatch(text) or _OPTIONAL.fullmatch(text)
    if not m:
        return None
    subject = m["form"] or "表单"
    names = _members(m["names"]) if m.re is _MANY_REQUIRED else (m["names"],)
    if not names or not all(_FIELD.fullmatch(s) for s in names):
        return None
    if any(not _catalog_member(s) or _QUALIFIER.search(s) for s in (subject, *names)):
        return None
    event = m["event"] or ""
    if m.re is _OPTIONAL:
        return ListRule("optional", subject, names, event=event)
    if event and m["action"] and event != m["action"]:
        return None
    return ListRule("required", subject, names, m["action"] or "", bool(m["prompt"]), event)


def _catalog(text: str) -> ListRule | None:
    if any(term in text for term in ("必填", "为空", "留空")):
        return _form_fields(text)
    if m := _REQUIRED.fullmatch(text):
        subject = m[1]
        names = _members(m["names"])
        if (names and _catalog_member(subject) and all(
                _catalog_member(name) and _FIELD.fullmatch(name) for name in names)):
            return ListRule("required", subject, names)
        return None
    for kind, pattern in _CATALOG.items():
        if not (m := pattern.fullmatch(text)):
            continue
        subject, count = m["subject"], int(number(m["count"]))
        if not _catalog_member(subject) or not 2 <= count <= 10:
            return None
        names = m["names"].split("、")
        # “本部门及下级”是一个整体。仅在末项明确并列且少一项时拆最后一个连接词。
        if len(names) + 1 == count and (last := re.fullmatch(r"([^及与和]+?)(?:与|和)([^及与和]+)", names[-1])):
            names[-1:] = last.groups()
        if count == len(names) == len(set(names)) and all(_catalog_member(n) for n in names):
            return ListRule(kind, subject, tuple(names))
        return None
    return None


def _members(text: str) -> tuple[str, ...]:
    # 只接受明确列举。末项的“与、及、和”可代替顿号。
    items = tuple(re.split(r"以及|[、及和与]", text))
    if (2 <= len(items) <= 8 and len(items) == len(set(items))
            and all(1 <= len(item) <= 18 and not _UNSAFE.search(item) for item in items)):
        return items
    return ()


@pure_line
def list_rule(raw: str) -> ListRule | None:
    if len(raw) > 400 or not any(k in raw for k in ("依赖", "边界输入", "至下", "到下", "而下", "取值",
                                                     "种结果", "类结果", "种来源", "指定方式", "填写", "分为", "必填", "为空", "留空")):
        return None
    if re.search(r"\d\s+\d", raw):
        return None
    text = compact(raw)
    if m := _LAYOUT.fullmatch(text):
        subject, fields, total = m.groups()
        names = _members(fields)
        if names and not _UNSAFE.search(subject) and (not total or len(names) == number(total)):
            return ListRule("layout", subject, names)
    elif m := _DEPENDENCY.fullmatch(text):
        subject, services = m.groups()
        names = _members(services)
        if (names and not _UNSAFE.search(subject)
                and all(len(n) > 2 and n.endswith(("服务", "接口")) for n in names)):
            return ListRule("degrade", subject, names)
    elif m := _BOUNDARIES.fullmatch(text):
        samples, total, field = m.groups()
        names = tuple(samples.replace("个字符", "字符").split("、"))
        unique = {v.replace("空字符串", "空文本").replace("全空格", "纯空格") for v in names}
        if len(unique) == len(names) == number(total):
            return ListRule("boundary", field, names)
    return _catalog(text)
