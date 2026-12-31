"""Read an approved deployment label without carrying business context or storing the reply."""
import json
import re
from datetime import datetime
from urllib.parse import urlparse

from app.core import url_guard
from app.runner.executor import _build_url, _request_with_limit


def source(case, build, base_url):
    request = case.request or {}
    path = request.get("path")
    # The API editor serializes unused controls as empty objects or null.
    empty = {"path_template": path, "headers": {}, "query": {}, "path_params": {},
             "body": None, "extract": [], "variables": []}
    request = {k: v for k, v in request.items() if k not in empty or v != empty[k]}
    base = urlparse(base_url)
    if (not isinstance(path, str) or not re.fullmatch(r"(/[A-Za-z0-9_-]+)+/?", path)
            or request != {"method": "GET", "path": path}
            or base.username is not None or base.query or base.fragment or base.params):
        raise ValueError("版本回查只接收固定路径的公开 GET，不支持参数、凭据或变量")
    checks = case.assertions or []
    status = {"type": "status_code", "expect": 200}
    if len(checks) == 2 and status in checks:
        field = checks[1] if checks[0] == status else checks[0]
        if (isinstance(field, dict) and isinstance(field.get("path"), str)
                and re.fullmatch(r"(?:\$\.)?(version|build|build_id|revision|commit)", field["path"])
                and field == {"type": "jsonpath", "path": field["path"], "expect": build}):
            return path, field["path"].removeprefix("$.")
    raise ValueError("版本回查需要 HTTP 200 和一条顶层版本字段等于清单构建号的 JSON 断言")


def _object(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("ambiguous response")
    return dict(pairs)


def check(data, path, field, build):
    status = "unavailable"
    try:
        url = _build_url(data.base_url, path)
        url_guard.validate_target(url, base_host=urlparse(data.base_url).hostname, allow_hosts=data.allow_hosts)
        code, _, body, too_large = _request_with_limit(
            "GET", url, limit=min(data.max_response_bytes or 65536, 65536), timeout=min(data.timeout or 3, 3),
            follow_redirects=False, trust_env=False, headers={"Cache-Control": "no-cache, no-store"},
        )
        if code == 200 and not too_large:
            obj = json.loads(body, object_pairs_hook=_object)
            value = obj.get(field) if isinstance(obj, dict) else None
            if isinstance(value, str) and value.strip():
                status = "matched" if value == build else "mismatch"
    except Exception:
        # Never return a URL, response, or exception string from a probe.
        pass
    return {"status": status, "at": datetime.utcnow().isoformat()}
