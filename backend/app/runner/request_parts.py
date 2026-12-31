"""平台与导出脚本共用的请求组装函数。保持可单独运行，不加载平台设置。"""
import re
from urllib.parse import quote


def _prepare_headers(raw_headers: dict, token: str) -> dict:
    headers = {
        key: (value.replace("{{token}}", token) if isinstance(value, str) else value)
        for key, value in (raw_headers or {}).items()
    }
    # V1.0.0 收尾修复（真实文档验收发现）：token 未配置时，模板 "Bearer {{token}}" 替换后
    # 会变成 "Bearer "（非法请求头值），导致整批执行报 Illegal header value。
    # 未配置 token 的鉴权头应整体丢弃，由目标接口按未鉴权处理并如实记录结果。
    headers = {
        key: value
        for key, value in headers.items()
        if value is not None
        and not (isinstance(value, str) and (not value.strip() or value.strip() == "Bearer"))
    }
    if token and not any(key.lower() == "authorization" for key in headers):
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _render_path(request: dict) -> str:
    template = request.get("path_template")
    if not template:
        return request.get("path") or "/"
    path = template
    params = request.get("path_params") or {}
    for name, meta in params.items():
        value = meta.get("value") if isinstance(meta, dict) else meta
        if value is None:
            value = ""
        # 必须按段编码：含 / ? # 的值会打穿目标接口（路径穿越/查询污染）
        path = path.replace("{" + name + "}", quote(str(value), safe=""))
    return re.sub(r"\{[^}]+\}", "", path)


def body_arguments(request: dict) -> dict:
    """历史字符串一律按原始文本发送。JSON 字符串需要显式标识。"""
    body = request.get("body")
    if body is None:
        return {}
    if isinstance(body, (bytes, bytearray)) or (isinstance(body, str) and request.get("body_format") != "json"):
        return {"content": body}
    return {"json": body}
