import hashlib
import json


def _canonical(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def canonical(obj) -> str:
    """规范化的 JSON 序列化（公开别名）：内容比较用，避免各模块各自实现。"""
    return _canonical(obj)


def build(parts: dict) -> str:
    return hashlib.sha256(_canonical(parts).encode("utf-8")).hexdigest()


def normalize_title(title: str) -> str:
    return " ".join((title or "").split()).strip().lower()


def normalize_request(request: dict) -> dict:
    request = request or {}
    path_params = (request.get("path_params") or {}) if isinstance(request, dict) else {}
    normalized_params = {
        str(key): (value.get("value") if isinstance(value, dict) else value)
        for key, value in (path_params.items() if isinstance(path_params, dict) else [])
    }
    return {
        "method": (request.get("method") or "").upper(),
        "path": request.get("path") or "",
        "query": request.get("query") or {},
        "body": request.get("body"),
        # 只将显式的 JSON 字符串与原始文本区分，已有请求的指纹保持不变。
        **({"body_format": "json"} if isinstance(request.get("body"), str) and request.get("body_format") == "json" else {}),
        "path_params": normalized_params,
        "assertions": [a.get("type") for a in (request.get("assertions") or [])] if isinstance(request, dict) else [],
    }


def rule_key(*, owner: str, category: str, field_loc: str, field_name: str, mutation: str) -> str:
    return build(
        {
            "kind": "rule",
            "owner": owner,
            "category": category,
            "field": f"{field_loc}.{field_name}",
            "mutation": mutation,
        }
    )


def llm_key(*, owner: str, category: str, title: str) -> str:
    return build(
        {
            "kind": "llm",
            "owner": owner,
            "category": category,
            "title": normalize_title(title),
        }
    )


def fuzz_key(*, owner: str, method: str, path_template: str, mutation_class: str, request: dict | None = None) -> str:
    parts = {
        "kind": "fuzz",
        "owner": owner,
        "method": (method or "").upper(),
        "path": path_template or "",
        "mutation": mutation_class,
    }
    if request is not None:
        # 内容寻址：同一变异类别的不同样例必须产生不同指纹，否则同指纹多行僵尸且永不 stale
        parts["request"] = normalize_request(request)
    return build(parts)
