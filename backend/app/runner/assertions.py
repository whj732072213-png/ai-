"""Shared native/exported assertion validation. Must remain standalone."""
import jsonschema


def json_equal(actual, expected):
    # Python equates True with 1 and False with 0, even inside dictionaries.
    if isinstance(actual, bool) or isinstance(expected, bool):
        return actual is expected
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(json_equal(a, b) for a, b in zip(actual, expected))
    if isinstance(actual, dict) and isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(json_equal(actual[k], expected[k]) for k in actual)
    return actual == expected


def check_schema_refs(node, *, pending=None):
    """Only preview may defer a template. Execution always checks the rendered reference."""
    if isinstance(node, list):
        for item in node:
            check_schema_refs(item, pending=pending)
    if isinstance(node, dict):
        for name, child in node.items():
            if name in ("$ref", "$dynamicRef", "$recursiveRef") and not str(child).startswith("#"):
                if not (pending and isinstance(child, str) and pending(child)):
                    raise ValueError("断言仅支持文档内的 Schema 引用")
            check_schema_refs(child, pending=pending)


def validate_assertions(assertions):
    if not assertions or not isinstance(assertions, list):
        raise ValueError("用例无断言，需人工补充后可执行")
    for item in assertions:
        if not isinstance(item, dict) or "expect" not in item:
            raise ValueError("断言缺少预期值")
        kind, value = item.get("type"), item["expect"]
        if kind in ("status_code", "status_not_in"):
            codes = [value] if kind == "status_code" and type(value) is int else value
            if not isinstance(codes, list) or not codes or any(type(c) is not int or not 100 <= c <= 599 for c in codes):
                raise ValueError("状态码断言需填写有效状态码")
        elif kind == "contains":
            if value is None or not str(value).strip():
                raise ValueError("文本断言不能为空")
        elif kind == "jsonpath":
            if not isinstance(item.get("path"), str) or not item["path"].strip():
                raise ValueError("JSON 路径不能为空，根节点请用 $")
        elif kind in ("json_schema", "schema"):
            if not isinstance(value, dict) or not value:
                raise ValueError("JSON Schema 断言不能为空")
            check_schema_refs(value)
            try:
                jsonschema.validators.validator_for(value).check_schema(value)
            except Exception:
                raise ValueError("非法 JSON Schema") from None
        else:
            raise ValueError("未知断言类型")


def _extract_found(payload, path: str) -> tuple[object, bool]:
    """按 `a.b[0].c`（可带 `$` 前缀）提取，返回 (值, 是否命中)；与 _extract 同语义但区分「未命中」与「值为 None」。"""
    if not path:
        return payload, True
    path = path.strip()
    if path.startswith("$"):
        path = path[1:]
    if path.startswith("."):
        path = path[1:]
    current = payload
    for part in path.split("."):
        name, _, index = part.partition("[")
        if name:
            if not isinstance(current, dict) or name not in current:
                return None, False
            current = current[name]
        if index:
            if not isinstance(current, list) or not index.endswith("]"):
                return None, False
            try:
                current = current[int(index.rstrip("]"))]
            except (ValueError, IndexError, TypeError):
                return None, False
    return current, True
