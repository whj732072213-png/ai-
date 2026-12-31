"""依据可回指的原句给出迁移建议。词义不明、删除缺证时保留待核对。"""
from collections import Counter
import re

from app.requirement.preparation import _test_direction, analyze
from app.requirement.version_examples import contrast

_ALLOW = re.compile(r"^(.*?)(?:允许|可以|支持)([^，,；;。]{3,})$")
_REMOVE = re.compile(r"^(.*?)(?:不再支持|不再允许|停用|禁止|不得|取消支持|废止|移除)([^，,；;。]{3,})$")


def _compact(text):
    return re.sub(r"\s+", "", text).strip("。；;")


def _anchors(row, rules):
    # 「短句」可能仅是长句的一部分。只在完整匹配，或作者明确引用原句时作为依据。
    candidates = {_compact(row["expected"]), _compact(row["label"].removeprefix("核对 · "))}
    quoted = re.findall("「([^「」]{4,150})」", row["expected"])
    candidates.update(map(_compact, quoted))
    return [r for r in rules if _compact(r) in candidates]


def _retire(anchored, rules):
    if (allow := _ALLOW.fullmatch(_compact(anchored))) and not re.search("不|未|仅|只|禁止|不得",allow[1]):
        for raw in rules:
            if (stop := _REMOVE.fullmatch(_compact(raw))) and stop.groups() == allow.groups():
                return raw
    return None


def _advice(row, rules, current, pairs, supplement):
    if len(anchors := _anchors(row, rules)) == 1:
        anchor = anchors[0]
        if not supplement and (stop := _retire(anchor, current)) and anchor not in current:
            return "retire", f"新原句「{stop[:120]}」明确限制了旧操作。只建议本版停用旧正向设计，需另查限制生效。", ""
        if pair := pairs.get(anchor):
            details = contrast(pair, supplement)
            row["proposed_label"] = row["label"].replace(anchor, pair["new"])[:160]
            return "edit", f"原句「{anchor[:100]}」变为「{pair['new'][:100]}」。", f"按「{pair['new']}」复查。{details}"
        if anchor in current:
            return "keep", f"原句「{anchor[:110]}」在两版一致。其他前提和适用范围仍需复核。", ""
        if supplement:
            return "review", "只提供了补充材料，未提到的原句继续保留。请核对是否存在例外。", ""
        return "review", f"「{anchor[:100]}」未逐字出现，可能改写。缺少明确废止依据。", ""
    if len(anchors) > 1:
        return "review", "同时关联多条旧原句，请拆开核对各自的适用条件。", ""
    # 没有引文的旧例，只凭共有术语不能写死新预期。仅当旧限制和主体唯一对应时给出改写提示。
    compact = _compact(row["label"] + "。" + row["expected"])
    matches = []
    for old, pair in pairs.items():
        value = re.search(r"\d+(?:\.\d+)?(?:小时|分钟|秒|元|条|件|张|次|间|人|个月|工作日)", _compact(old))
        if not value or not re.search(r"(?<![\d.])" + re.escape(value[0]), compact):
            continue
        subject = re.split("时限|不超过|耗时|超过|最多|至少|低于|高于|上限|下限|大于|小于", _compact(old)[:value.start()])[0]
        if len(subject) >= 2 and subject in compact:
            matches.append(pair)
    if len(matches) == 1:
        pair = matches[0]
        return ("edit", f"同一主体出现旧数值，需确认是否对应「{pair['old'][:100]}」。",
                f"若适用「{pair['new']}」，按以下样本复核。{contrast(pair, supplement)}")
    return "review", "未找到可一一对应的原句。请核对旧版设计适用范围，未选择不会带入。", ""


def _coalesce(row, scenarios, proposed, claimed):
    """仅当对应单条原句的自动回查仍原样存在时，允许在明确选择修改后合并进本版。"""
    label = row.get("proposed_label")
    if not label or label == row["label"]:
        return
    matches = [(i,s) for i,s in enumerate(scenarios, 1) if s["label"] == label]
    if not matches:
        return
    i, target = matches[0]
    if (len(matches) == 1 and i not in claimed and label.startswith("核对 · ")
            and target["expected"] == _test_direction(label.removeprefix("核对 · "))):
        row.update(target_position=i, target_expected=target["expected"])
        claimed.add(i)
    elif target["expected"] != proposed:
        row["proposed_label"] = "旧例修订 · " + label[:140]


def advise(context, rows, source, draft):
    old_rules = list(dict.fromkeys(analyze(source["text"])[0]["rules"]))
    rules = list(dict.fromkeys(draft["analysis"]["rules"]))
    pairs = {p["old"]: p for p in draft["changes"].get("comparisons", [])}
    supplement = draft["mode"] == "supplement"
    scenarios = draft["sheet"]["scenarios"]
    names = Counter(s["label"] for s in scenarios)
    if not rows:
        for i, raw in enumerate(old_rules[:50], 1):
            if len(raw) <= 1000:
                rows.append({"key": f"rule:{i}", "kind":"rule", "label": "原句 · " + raw[:140],
                             "expected": raw, "can_edit_case":False})
    seen = {item["label"] for note in draft["review_notes"] if not note["question"] and note["current"]
            for item in note["items"] if item["action"] in ("keep", "edit") and
            any(item["label"] == s["label"] and item.get("expected") == s["expected"] for s in scenarios)}
    claimed, prior_names = set(), set()
    for row in rows:
        action, reason, proposed = _advice(row, old_rules, rules, pairs, supplement)
        if names[row["label"]] and not any(
            s["expected"] == row["expected"] and s["label"] == row["label"] for s in scenarios
        ):
            action = "review"
            reason = "本版已有同名、预期不同的设计。若要另存，请选择修改并区分标题。"
        if row["label"] in prior_names:
            action, reason = "review", "旧版有多项同名设计。请核对编号，并在迁移前区分标题。"
        if action == "edit":
            _coalesce(row, scenarios, proposed, claimed)
        prior_names.add(row["label"])
        seen.add(row["label"])
        row.update(action=action, reason=reason, proposed=proposed)
    for i, item in enumerate(scenarios, 1):
        if item["label"] not in seen and i not in claimed:
            rows.append({
                **item, "kind": "new", "key": f"new:{i}", "target_position": i,
                "action": "add", "can_edit_case": False, "proposed": item["expected"],
                "reason": "本版准备单已有此项，旧版没有同名设计。可确认或改写，未选择仍保留草稿。",
            })
    context.update(rule="", check="", blocked="", summary=draft["changes"]["impact"],
                   source_title=source["title"])
