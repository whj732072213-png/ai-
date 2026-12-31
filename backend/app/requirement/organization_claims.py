"""组织结构、编码及有效版本。只按完整字段清单、明确作用域与动作取证。"""
import re

from app.requirement.application_claims import Claim, SMALL_COUNT, number
from app.requirement.permissions import comparison_text

_TREE = re.compile(
    r"(?:组织架构|组织结构|部门架构)(?:以|按)树形(?:结构)?(?:呈现|展示|显示),每(?:个|一)(组织单元|部门)"
    rf"(?:包含|包括)([\w、]{{3,120}}?)(?<![\d零一二两三四五六七八九十])({SMALL_COUNT})(?:项|个)(?:要素|字段|属性)"
)
_FIELD = re.compile(r"(?:(?:组织|部门)?(?:编码|名称)|上级(?:单元|组织|部门)|负责人|层级|成本中心|生效日期|失效日期)")
_SUBJECT = r"((?:组织|部门|机构|岗位|门店|供应商|员工|客户|商品|用户|设备|会员|产品|项目|货位|库位|货架|物料|仓库)(?:编码|编号|代码)|(?:员工)?工号)"
_SCOPE = r"(企业|公司|机构|组织|租户|门店|部门|项目|仓库|园区|团队|学校)"
_UNIQUE = r"(?:必须|须|应)?(全局唯一|仅(?:部门|组织|门店)内唯一|无需全局唯一)"
_EDIT = r"(?:创建|建立|新增)后(不可|禁止|不允许|不得|不能|可|可以|允许)(?:修改|更改)"
_DESCRIPTION = r"(?:,作为与(?:财务|门禁|人事|考勤)(?:、(?:财务|门禁|人事|考勤)){0,5}(?:等)?(?:外部)?系统对接的稳定标识)?"
_KEY = re.compile(rf"{_SUBJECT}{_UNIQUE}(?:(?:,?且|,){_EDIT})?{_DESCRIPTION}")
_EDIT_ONLY = re.compile(rf"{_SUBJECT}{_EDIT}")
_LOCAL_KEY = r"((?:员工|职员)?工号|学号|会员卡号|(?:组织|机构|岗位|员工|会员|客户|供应商|设备|部门|门店|学生|用户|合同|货位|库位|货架|物料|商品|产品|项目)(?:编码|编号|代码))"
_LOCAL_UNIQUE = r"((?:不得|不可|不能|不允许|允许|可以)重复|(?:必须|须|应|要)?(?:保持)?唯一)"
_AFTER = (r"(?:(?:[,;]且?|且)(?:一旦(?:创建|建立)(?:就|即)?|(?:创建|新增|建立)(?:成功)?后),?"
          r"(不得|不可(?:以)?|不能|不允许|禁止|无权|可|可以|允许)(?:修改|编辑|变更|更改))?")
_SCOPED_KEY = re.compile(rf"{_LOCAL_KEY}在(?:同一?(?:个)?|每个|各)?{_SCOPE}(?:范围)?[内下]{_LOCAL_UNIQUE}{_AFTER}")
_SCOPE_FIRST = re.compile(rf"在?(?:同一?(?:个)?|每个|各){_SCOPE}(?:范围)?[内下]的?,?{_LOCAL_KEY}{_LOCAL_UNIQUE}{_AFTER}")
_DUPLICATE = re.compile(
    rf"同一{_SCOPE}内,?{_SUBJECT}(?:不得重复|不允许重复|必须唯一),"
    rf"重复(?:的)?(?:{_SUBJECT}|(编号|编码|代码|工号))时,?(?:拒绝|禁止|不得)(保存|提交)"
)
_ACTIONS = r"((?:新建|调整|撤销)(?:[、与和及](?:新建|调整|撤销)){0,2})"
_DAY = r"(“生效日期”|「生效日期」|生效日期|生效日|申请日期|申请日|提交日)"
_DATES = re.compile(
    rf"{_ACTIONS}(组织单元|部门)(?:均|都)?以{_DAY}为基准,(不允许|禁止|不得|允许|可以)直接修改历史数据"
)
_VERSION = re.compile(
    rf"(组织架构|组织单元|部门)的{_ACTIONS}(?:均|都)?按{_DAY}生成版本,"
    r"历史版本查询结果正确,(?:重叠区间保存被(拒绝|允许)|区间重叠时(拒绝|允许)保存)"
)
_REVOKE = re.compile(
    r"(组织单元|部门)被撤销时,其失效日期(?:设为|置为|为)(撤销生效日|提交日|申请日),历史版本(保留|留存|删除)"
)


def field_key(name: str) -> str:
    return "上级" if name.startswith("上级") else name.removeprefix("组织").removeprefix("部门")


def _schema(raw: str):
    if "树形" in raw and (m := _TREE.fullmatch(comparison_text(raw).removesuffix("。"))):
        return m[1], tuple(re.split("[、与及和]", m[2])), int(number(m[3]))
    return None


def _valid(names, size):
    return len(set(map(field_key, names))) == len(names) == size


def invalid_schema(raw: str) -> bool:
    if fields := _schema(raw):
        return not _valid(*fields[1:])
    return False


def _modification(edit: str | None) -> str:
    if not edit:
        return ""
    return "可修改" if edit in ("可以", "允许", "可") else "不可修改"


def organization_rule(raw: str) -> Claim | None:
    if not any(key in raw for key in ("树形", "唯一", "重复", "创建后", "建立后", "新增后", "同一", "生效", "历史")):
        return None
    if schema := _schema(raw):
        entity, fields, size = schema
        if _valid(fields, size) and all(_FIELD.fullmatch(x) for x in fields):
            return Claim("tree", (entity, *fields))
        return None
    text = comparison_text(raw).removesuffix("。")
    if m := _DUPLICATE.fullmatch(text):
        scope, field, full, suffix, action = m.groups()
        if (full and full == field) or (suffix and field.endswith(suffix)):
            return Claim("scoped_rejection", (field, scope, action))
        return None
    if (m := _SCOPED_KEY.fullmatch(text)) or (m := _SCOPE_FIRST.fullmatch(text)):
        field, scope = (m[1], m[2]) if m.re is _SCOPED_KEY else (m[2], m[1])
        unique = "允许重复" if m[3] in ("允许重复", "可以重复") else "唯一"
        return Claim("scoped_key", (field, scope, unique, _modification(m[4])))
    if (m := _KEY.fullmatch(text)) or (m := _EDIT_ONLY.fullmatch(text)):
        scope, edit = (m[2], m[3]) if m.re is _KEY else ("", m[2])
        return Claim("key", (m[1], scope, _modification(edit)))
    if m := _REVOKE.fullmatch(text):
        return Claim("revoke", (m[1], m[2], "删除" if m[3] == "删除" else "保留"))
    for kind, pattern in (("dates", _DATES), ("version", _VERSION)):
        if m := pattern.fullmatch(text):
            entity, verbs = (m[2], m[1]) if kind == "dates" else (m[1], m[2])
            actions = re.split("[、与和及]", verbs)
            day = m[3].strip("“”「」").replace("日期", "日")
            permission = m[4] if kind == "dates" else (m[4] or m[5])
            allowed = permission in ("允许", "可以")
            if len(set(actions)) == len(actions):
                return Claim(kind, (entity, day, "允许" if allowed else "禁止", *actions))
    return None


def organization_dimensions(rule: Claim):
    kind, (entity, *parts) = rule
    if kind == "tree":
        yield f"{entity}的树形结构要素", tuple(sorted(map(field_key, parts)))
    elif kind == "scoped_rejection":
        yield f"{entity}在同一{parts[0]}内的唯一性", ("唯一",)
    elif kind in ("key", "scoped_key"):
        if kind == "scoped_key":
            # 同一范围内不能重复，与全局唯一可以同时成立。
            yield f"{entity}在同一{parts[0]}内的唯一性", (parts[1],)
        elif parts[0]:
            yield f"{entity}的唯一范围", (parts[0],)
        if parts[-1]:
            yield f"{entity}创建后的修改权限", (parts[-1],)
    elif kind == "revoke":
        yield f"{entity}撤销时的失效日期", (parts[0],)
        yield f"{entity}撤销后的历史版本", (parts[1],)
    else:
        day, direction, *actions = parts
        for action in actions:
            yield f"{entity}{action}的日期依据", (day,)
            key = "直接修改历史" if kind == "dates" else "保存重叠区间"
            yield f"{entity}{action}时能否{key}", (direction,)
