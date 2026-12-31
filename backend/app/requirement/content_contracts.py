"""文档、公告、文章等发布流程。双语状态只消解已知等价别名，例外与局部匹配不纳入。"""
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.field_contracts import listed_text
from app.requirement.permission_tables import operations


class ContentRule(NamedTuple):
    kind: str
    parts: tuple


_OBJECT = r"(文章|公告|稿件|文档|新闻|内容|页面|通知|资讯)"
_ROLE = r"((?:内容|系统|站点|网站|栏目|部门|业务|项目)?(?:编辑|管理员|主管|负责人|运营|审核员|发布员))"
_VIEWER = r"((?:普通|前台|匿名|未登录)?(?:读者|用户|访客))"
_COUNTER = r"(阅读量|浏览量|点击量|访问量)"
_STATE = r"(草稿|已发布|已归档|待审核|已下架|已撤回)"
_ALIASES = {"草稿(draft)":"草稿", "已发布(published)":"已发布", "已归档(archived)":"已归档"}
_OPERATION = r"(?:发布|归档|重新发布|删除|恢复|创建|编辑|撤回|下架)"
_RULES = {
    "default": rf"(?:新建|创建){_OBJECT}(?:的)?状态(?:默认为|默认是){_STATE}",
    "draft": rf"草稿(?:可以|可)(?:随时)?保存修改,{_VIEWER}(?:看不到|不能查看|不可查看)草稿",
    "author": rf"{_ROLE}(?:可以|可)创建、修改草稿,但(?:不能|不得|禁止)发布{_OBJECT}",
    "exclusive": rf"(?:只有|仅){_ROLE}(?:可以|可|能)(?:执行)?({_OPERATION}(?:、{_OPERATION}){{1,6}})(?:操作)?",
    "submit": rf"草稿(?:送审|提交审核)后状态仍(?:是|为)(草稿|draft),但(?:需|须|需要)通知{_ROLE}处理[;,]系统不自动发布(?:任何)?内容",
    "publish": r"草稿(?:可以|可)发布为已发布",
    "publication_time": r"发布时(?:如果|若)发布时间为空,自动(?:取|使用)当前时间[;,]也(?:可以|可)(?:显式|手动)?指定发布时间",
    "before": rf"发布时间(?:不得|不能|不可|不)早于{_OBJECT}(?:的)?创建时间",
    "instant": rf"发布成功后(?:对)?{_VIEWER}立即可见",
    "visibility": rf"(?:{_VIEWER})?只能读取已发布{_OBJECT},(?:不能|不得)读取草稿(?:和|与)已归档\2",
    "archive": rf"已发布{_OBJECT}(?:可以|可)归档为已归档",
    "archived": rf"归档后对{_VIEWER}不可见,后台仍(?:然)?可查询",
    "frozen": rf"已归档{_OBJECT}(?:不能|不得)直接修改内容,必须重新发布后才能修改",
    "republish": rf"已归档{_OBJECT}(?:可以|可)重新发布,状态(?:回到|变为)(?:published|已发布)",
    "republish_time": r"重新发布时自动更新发布时间为当前时间",
    "soft": rf"删除{_OBJECT}必须是软删除[: ,]标记删除,不物理删除数据",
    "hidden": rf"软删除的{_OBJECT}对{_VIEWER}[与和]((?:普通|内容)?编辑)不可见,{_ROLE}可恢复",
    "restore": rf"恢复后{_OBJECT}回到删除前的状态",
    "increment": rf"{_VIEWER}每阅读一(?:篇|条|份){_OBJECT},系统为该\2累计一次{_COUNTER}:?",
    "initial": rf"{_OBJECT}(?:带|有){_COUNTER}字段(?:\([a-zA-Z_]\w{{0,25}}\))?,初始(?:值)?为([0-9]{{1,8}}),只增不减",
    "nonnegative": rf"{_COUNTER}只增不减,(?:不得|不能)为负数",
    "popular": rf"后台(?:可|可以)按{_COUNTER}排序查看最受欢迎的{_OBJECT}",
    "pagination": r"(?:列表)?支持分页:每页默认([1-9]\d{0,3})条,最大([1-9]\d{0,3})条",
}
_PATTERNS = {k: re.compile(v) for k, v in _RULES.items()}
_SORT = re.compile(r"(发布时间|创建时间|标题|名称|浏览量|阅读量|更新时间)(倒序|降序|正序|升序)")
_FILTER = re.compile(r"按(状态|栏目|分类|作者|标题|名称|部门|类型)(关键词模糊搜索|过滤|筛选|精确匹配)")
_LIST = re.compile(rf"(?:{_OBJECT})?列表支持(排序)?:(.+)")


@pure_line
def content_rule(raw: str) -> ContentRule | None:
    if not re.search(r"发布|归档|草稿|删除|列表|分页|状态|阅读|浏览量|点击量|访问量|恢复", raw):
        return None
    text = listed_text(raw)
    for alias, state in _ALIASES.items():
        text = text.replace(alias, state)
    if m := _LIST.fullmatch(text):
        object_name, sort, terms = m.groups()
        values = terms.split("、")
        pattern = _SORT if sort else _FILTER
        if len(values) <= 8 and all(pattern.fullmatch(t) for t in values):
            pairs = tuple(pattern.fullmatch(t).groups() for t in values)
            if len(set(k for k, _ in pairs)) == len(pairs):
                return ContentRule("sort" if sort else "filter", (object_name or "记录", pairs))
    for kind, regex in _PATTERNS.items():
        if m := regex.fullmatch(text):
            parts = m.groups("")
            if kind == "pagination":
                size, limit = map(int, parts)
                return ContentRule(kind, (size, limit)) if size <= limit else None
            if kind == "exclusive":
                ops = operations(parts[1].replace("、","/"))
                if not ops or len(ops) != len(set(ops)):
                    return None
                return ContentRule(kind, (parts[0],tuple(ops)))
            return ContentRule(kind, parts)
    return None


def content_dimensions(rule):
    if rule.kind == "pagination":
        yield "列表的默认页容量与上限", rule.parts
    elif rule.kind == "default":
        yield rule.parts[0]+"的初始状态", (rule.parts[1],)
    elif rule.kind == "initial":
        yield rule.parts[0]+rule.parts[1]+"的初始值", (int(rule.parts[2]),)
    elif rule.kind == "author":
        role, _ = rule.parts
        for action in ("创建草稿","修改草稿","发布"):
            yield f"{role}的{action}权限", (action != "发布",)
    elif rule.kind == "exclusive":
        role, ops = rule.parts
        for action in ops:
            yield f"{action}的唯一授权角色", (role,)
