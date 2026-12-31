"""接口复测的阅读视图。先使用冻结的原值比较，只向页面发送可展示的值。"""

import json

from app.runner.assertion_diagnostics import sensitive_path
from app.runner.executor import _private_field, has_inline_secret
from app.runner.assertions import json_equal

_MISSING = object()
_HIDDEN = "已隐藏"


def _protected(parent, key):
    if _private_field(key):
        return True
    if key in ("expect", "expected", "value") and sensitive_path(parent.get("path")):
        return True
    if key in ("path", "path_template") and has_inline_secret({key: parent[key]}):
        return True
    # 路径可能已将票号等参数拼成明文，同时保留了参数模板。
    if key == "path" and isinstance(parent.get("path_params"), dict):
        return any(_private_field(k) and str(v) in str(parent[key]) for k, v in parent["path_params"].items())
    return False


def _public(value):
    if isinstance(value, dict):
        return {key: _HIDDEN if _protected(value, key) else _public(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_public(item) for item in value]
    return value


def public_snapshot(snapshot):
    if not isinstance(snapshot, dict):
        return snapshot
    return {
        key: _public(value) if key in ("request", "assertions") else value for key, value in snapshot.items()
    }


def _display(value, protected):
    if value is _MISSING:
        return "未设置"
    if protected:
        return _HIDDEN
    if isinstance(value, str):
        return value if value else "空字符串"
    return json.dumps(_public(value), ensure_ascii=False, sort_keys=True)


def _changes(path, old, new, protected=False):
    if old is new:
        return
    if not protected:
        # 从空查询添加第一个参数、移除最后一个参数时，也要定位到叶子字段。
        # 敏感键继续走下层的保护判断。空容器本身仍按实际内容展示。
        if old is _MISSING and isinstance(new, dict) and new:
            old = {}
        if new is _MISSING and isinstance(old, dict) and old:
            new = {}
        if isinstance(old, dict) and isinstance(new, dict):
            for key in dict.fromkeys([*old, *new]):
                private = any(key in item and _protected(item, key) for item in (old, new))
                yield from _changes(f"{path}.{key}", old.get(key, _MISSING), new.get(key, _MISSING), private)
            return
        if isinstance(old, list) and isinstance(new, list):
            for index in range(max(len(old), len(new))):
                yield from _changes(
                    f"{path}[{index}]",
                    old[index] if index < len(old) else _MISSING,
                    new[index] if index < len(new) else _MISSING,
                )
            return
    if type(old) is type(new) and json_equal(old, new):
        return
    before, after = _display(old, protected), _display(new, protected)
    if not protected and before == after and type(old) is not type(new):
        # 例：数字 200 与字符串 "200" 的外观相同，断言语义不同。
        if isinstance(old, str):
            before = json.dumps(old, ensure_ascii=False)
        if isinstance(new, str):
            after = json.dumps(new, ensure_ascii=False)
    yield {"path": path, "before": before, "after": after, "protected": protected}


def comparable_api(snapshot, field):
    value = snapshot.get(field)
    if field != "request" or not isinstance(value, dict):
        return value
    # 编辑器可能自动补齐与路径完全相同的模板，以及原先省略的空参数集合。
    result = dict(value)
    if not result.get("path_template") or result["path_template"] == result.get("path"):
        result.pop("path_template", None)
    for key in ("headers", "path_params", "query"):
        if result.get(key) in (None, {}):
            result.pop(key, None)
    return result


def api_changes(before, after):
    return [
        change
        for field in ("request", "assertions")
        for change in _changes(field, comparable_api(before, field), comparable_api(after, field))
    ]
