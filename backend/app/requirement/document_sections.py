"""独立一级业务章节。整份与分段需要得出相同的有效原句和检查，才能自动分开。"""
import re
from typing import NamedTuple

from app.core.cache import sha256

_HEADING = re.compile(r"(?m)^(#{1,6})[ \t]+([^\n\r]+)")
_TOPIC = re.compile(r"[\w· &]{1,34}(?:管理|模块|业务说明)")
_UNSAFE = re.compile(r"不做|不适用|例外|除外|以下|待定|试行|仅|临时|示例|假设|旧版|草案|背景|附录|历史|方案|参考|待确认|待讨论")


class Section(NamedTuple):
    title: str
    start: int
    end: int
    line: int

    def body(self, raw):
        return raw[self.start:self.end]


def boundaries(raw: str) -> list[Section]:
    headings=list(_HEADING.finditer(raw))
    if not headings or raw[:headings[0].start()].strip():
        return []
    depth=min(len(h[1]) for h in headings)
    tops=[h for h in headings if len(h[1])==depth]
    if tops[0]!=headings[0] or not 2<=len(tops)<=16:
        return []
    result=[]
    for i,h in enumerate(tops):
        title=h[2].strip()
        if not _TOPIC.fullmatch(title) or _UNSAFE.search(title):
            return []
        end=tops[i+1].start() if i+1<len(tops) else len(raw)
        part=raw[h.start():end].rstrip()
        if not part[len(h[0]):].strip():
            return []
        result.append(Section(title,h.start(),h.start()+len(part),raw.count("\n",0,h.start())+1))
    return result if len({s.title.casefold() for s in result})==len(result) else []


def section_text(raw,info):
    """重读时不能按客户端行号或随意截取一块原文。"""
    if not raw or not isinstance(info,dict):
        return None
    if "section" not in info:
        return raw
    if info.get("full_hash")!=sha256(raw):
        return None
    for section in boundaries(raw):
        if section._asdict()==info["section"]:
            return section.body(raw)
    return None


def module_plans(raw, preview=None):
    """不沿用按标题猜出的范围。确认没有共享约束、重复引文、缺项或冲突。"""
    parts=boundaries(raw)
    if not parts:
        return []
    from app.requirement.preparation import preview_text
    full=preview or preview_text(raw,False,with_actions=True)
    view=full.get("action_preview")
    if not view or any(view[k] for k in ("truncated","pending","unmapped")) or any(
        full["analysis"].get(k) for k in ("context","unclear","excluded")
    ):
        return []
    rules, rows, result=[], [], []
    for section in parts:
        material=preview_text(section.body(raw),False,with_actions=True)
        section_rules=material["analysis"]["rules"]
        panel=material["action_preview"]
        if (not panel["planned"] or panel["truncated"] or panel["pending"] or panel["unmapped"]
                or panel["eligible"]!=len(section_rules)):
            return []
        rules.extend(section_rules)
        rows.extend({**row,"line":row["line"]+section.line-1} for row in panel["rows"])
        hint=dict(title=section.title,line=section.line,rules=len(section_rules),planned=panel["planned"],
                  exploratory=panel["exploratory"])
        result.append((section,hint,material["sheet"]))
    if rules!=full["analysis"]["rules"] or rows!=view["rows"] or len(set(rules))!=len(rules):
        return []
    return result


def propose_modules(raw, material):
    if plans:=module_plans(raw,material):
        material["modules"]=[hint for _,hint,_ in plans]
