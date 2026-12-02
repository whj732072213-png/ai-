"""Word 接口文档解析。

目标：把“接口总览 + 每个接口的请求方式/参数表/响应/错误码”转成 ApiSpec，
让接口测试点/用例能按参数生成，而不是只按 method/path 生成空壳。

只依赖 python-docx 已抽取的 ordered_blocks，不引入新依赖。
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.cache import sha256, sha256_bytes
from app.core.db import release_content_hash
from app.ingest import extractors
from app.models import ApiSpec, Document, DocumentVersion

HTTP_METHODS = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}
FIELD_HEADERS = {"字段", "参数", "参数名", "名称", "field", "name"}
TYPE_HEADERS = {"类型", "参数类型", "type"}
REQUIRED_HEADERS = {"必填", "是否必填", "required"}
DESC_HEADERS = {"说明", "描述", "备注", "description"}
ERROR_CODE_HEADERS = {"错误码", "错误编码", "异常码", "返回码", "业务码", "code"}


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _row_cells(row: list) -> list[str]:
    return [_norm(cell) for cell in row]


def _find_header(table: list[list], names: set[str]) -> int | None:
    if not table:
        return None
    header = _row_cells(table[0])
    for index, cell in enumerate(header):
        if cell.lower() in {name.lower() for name in names}:
            return index
    return None


def _is_param_table(table: list[list]) -> bool:
    return _find_header(table, FIELD_HEADERS) is not None and (
        _find_header(table, TYPE_HEADERS) is not None or _find_header(table, REQUIRED_HEADERS) is not None
    )


def _looks_like_interface_table(table: list[list]) -> bool:
    if not table:
        return False
    header = {cell.lower() for cell in _row_cells(table[0])}
    return ("方法" in header or "method" in header) and ("路径" in header or "path" in header)


def looks_like_interface(parsed: dict) -> bool:
    blocks = parsed.get("ordered_blocks") or []
    text = "\n".join(_norm(block.get("text")) for block in blocks if block.get("type") == "paragraph")
    has_params_table = any(
        block.get("type") == "table" and _is_param_table(block.get("rows") or [])
        for block in blocks
    )
    if (
        has_params_table
        and len(re.findall(r"请求路径\s*[:：]", text)) >= 2
        and len(re.findall(r"请求方式\s*[:：]", text)) >= 2
    ):
        return True
    return any(
        block.get("type") == "table" and _looks_like_interface_table(block.get("rows") or [])
        for block in blocks
    )


def _schema_for(type_cell: str, description: str) -> dict:
    raw = _norm(type_cell)
    lower = raw.lower()
    schema: dict[str, Any]
    if any(token in lower for token in ("long", "integer", "int")):
        schema = {"type": "integer"}
    elif any(token in lower for token in ("number", "decimal", "float", "double")):
        schema = {"type": "number"}
    elif "bool" in lower:
        schema = {"type": "boolean"}
    elif any(token in lower for token in ("array", "list")):
        schema = {"type": "array", "items": {}}
    elif "object" in lower or "json" in lower:
        schema = {"type": "object"}
    else:
        schema = {"type": "string"}
        match = re.search(r"\((\d+)\)", raw)
        if match:
            schema["maxLength"] = int(match.group(1))
    desc = f"{raw} {description}"
    if re.search(r"yyyy[-/]MM[-/]dd\s+HH[:：]mm", desc):
        schema["format"] = "date-time"
    elif re.search(r"yyyy[-/]MM[-/]dd", desc):
        schema["format"] = "date"
    elif re.search(r"yyyy[-/]MM(?![-/]dd)", desc):
        schema["format"] = "year-month"
    # 说明里的数值范围：1 至 10 / 0~30 / 7-30
    range_match = re.search(r"(\d+)\s*(?:至|到|~|～|-)\s*(\d+)", description)
    if range_match and schema.get("type") in {"integer", "number"}:
        low, high = int(range_match.group(1)), int(range_match.group(2))
        if low < high:
            schema["minimum"], schema["maximum"] = low, high
    # 说明里常见的枚举：取值：APP、MINI、H5、PC / 客户端类型：APP、MINI、H5、PC
    enum_match = re.search(
        r"(?:取值|枚举|可选值)\s*[:：]\s*([A-Za-z0-9_\-]+(?:\s*[、/,，]\s*[A-Za-z0-9_\-]+)+)",
        description,
    ) or re.search(
        r"[:：]\s*([A-Z][A-Z0-9_\-]*(?:\s*[、/,，]\s*[A-Z][A-Z0-9_\-]*)+)",
        description,
    )
    if enum_match:
        values = [item.strip() for item in re.split(r"[、/,，]", enum_match.group(1)) if item.strip()]
        if values:
            schema["enum"] = values
    return schema


def _split_fields(field: str) -> list[str]:
    # “pageNo、pageSize”“beginTime、endTime”是同一行两个字段；带 [] 的嵌套字段不拆
    if "[]" in field:
        return [field]
    parts = [part.strip() for part in re.split(r"[、,，]", field) if part.strip()]
    return parts or [field]


def _add_body_field(
    props: dict,
    required: list[str],
    field: str,
    schema: dict,
    is_required: bool,
) -> None:
    if "[]" in field:
        parent, _, child = field.partition("[].")
        if not child:
            props[parent] = {"type": "array", "items": {}}
            if is_required and parent not in required:
                required.append(parent)
            return
        parent_schema = props.setdefault(parent, {"type": "array", "items": {"type": "object", "properties": {}}})
        items = parent_schema.setdefault("items", {"type": "object", "properties": {}})
        child_props = items.setdefault("properties", {})
        child_props[child] = schema
        if is_required:
            child_required = items.setdefault("required", [])
            if child not in child_required:
                child_required.append(child)
        return
    props[field] = schema
    if is_required and field not in required:
        required.append(field)


def _parse_params(
    table: list[list],
    method: str,
    path: str,
) -> tuple[dict, dict, list[str]]:
    field_idx = _find_header(table, FIELD_HEADERS)
    type_idx = _find_header(table, TYPE_HEADERS)
    required_idx = _find_header(table, REQUIRED_HEADERS)
    desc_idx = _find_header(table, DESC_HEADERS)
    if field_idx is None:
        return {}, {}, []
    path_names = set(re.findall(r"\{([A-Za-z0-9_]+)\}", path))
    params: dict[str, dict] = {}
    body_props: dict[str, dict] = {}
    body_required: list[str] = []
    issues: list[str] = []
    for row in table[1:]:
        cells = _row_cells(row)
        if field_idx >= len(cells):
            continue
        raw_field = cells[field_idx]
        if not raw_field or raw_field in {"字段", "参数"}:
            continue
        type_cell = cells[type_idx] if type_idx is not None and type_idx < len(cells) else ""
        required_cell = cells[required_idx] if required_idx is not None and required_idx < len(cells) else ""
        description = cells[desc_idx] if desc_idx is not None and desc_idx < len(cells) else ""
        is_required = required_cell.startswith("是") or required_cell.lower() in {"true", "yes"}
        # 说明里写“必填”但必填列写“否”的，按条件必填处理并留痕
        if not is_required and "必填" in description:
            issues.append(f"{raw_field}：说明标注必填，必填列为“{required_cell or '空'}”，按条件必填处理")
        for field in _split_fields(raw_field):
            schema = _schema_for(type_cell, description)
            if field in path_names:
                params[f"path.{field}"] = {"required": True, "schema": schema}
            elif "header" in type_cell.lower() or field.lower().startswith(("wechatpay-", "x-")):
                params[f"header.{field}"] = {"required": is_required, "schema": schema}
            elif method.upper() in {"GET", "DELETE", "HEAD", "OPTIONS"}:
                params[f"query.{field}"] = {"required": is_required, "schema": schema}
            else:
                _add_body_field(body_props, body_required, field, schema, is_required)
    body_schema = {}
    if body_props:
        body_schema = {"type": "object", "properties": body_props}
        if body_required:
            body_schema["required"] = body_required
    return params, body_schema, issues


def _operation_from_table(table: list[list]) -> list[dict]:
    header = _row_cells(table[0]) if table else []
    method_idx = next((i for i, cell in enumerate(header) if cell.lower() in {"方法", "method"}), None)
    path_idx = next((i for i, cell in enumerate(header) if cell.lower() in {"路径", "path"}), None)
    name_idx = next((i for i, cell in enumerate(header) if cell.lower() in {"接口名称", "名称", "name"}), None)
    if method_idx is None or path_idx is None:
        return []
    operations = []
    seen = set()
    for row in table[1:]:
        cells = _row_cells(row)
        if max(method_idx, path_idx) >= len(cells):
            continue
        path = cells[path_idx].strip("` ")
        if not path.startswith("/"):
            continue
        name = cells[name_idx] if name_idx is not None and name_idx < len(cells) else path
        for method in [part.strip().upper() for part in cells[method_idx].split("/") if part.strip()]:
            if method not in HTTP_METHODS or (method, path) in seen:
                continue
            seen.add((method, path))
            operations.append({"method": method, "path": path, "name": name, "auth": "", "idem": "", "params": {}, "body": {}, "issues": []})
    return operations


def parse_operations(parsed: dict) -> list[dict]:
    blocks = parsed.get("ordered_blocks") or []
    operations: list[dict] = []
    current_heading = ""
    seen: set[tuple[str, str]] = set()

    for index, block in enumerate(blocks):
        if block.get("type") == "paragraph":
            text = _norm(block.get("text"))
            style = (block.get("style") or "").lower()
            if style.startswith("heading") and text:
                current_heading = text
                continue
            match = re.search(
                r"请求方式\s*[:：]\s*([A-Za-z]+).*?请求路径\s*[:：]\s*(\S+).*?鉴权\s*[:：]\s*(.*?)\s+幂等\s*[:：]\s*(\S+)",
                text,
            )
            if not match:
                continue
            method = match.group(1).upper()
            path = match.group(2).strip("` ")
            auth_raw = match.group(3).strip()
            idem = match.group(4).strip()
            if method not in HTTP_METHODS or not path.startswith("/") or (method, path) in seen:
                continue
            seen.add((method, path))
            params: dict = {}
            body: dict = {}
            issues: list[str] = []
            # 向后找最近的一个参数表（下一接口/标题前）
            for nxt in blocks[index + 1 :]:
                if nxt.get("type") == "paragraph":
                    nxt_text = _norm(nxt.get("text"))
                    if "请求路径" in nxt_text or (nxt.get("style") or "").lower().startswith("heading"):
                        break
                    continue
                rows = nxt.get("rows") or []
                if _is_param_table(rows):
                    params, body, issues = _parse_params(rows, method, path)
                    break
            operations.append(
                {
                    "method": method,
                    "path": path,
                    "name": current_heading or f"{method} {path}",
                    "auth": auth_raw,
                    "idem": idem,
                    "params": params,
                    "body": body,
                    "issues": issues,
                }
            )

    if operations:
        return operations
    # 没有逐接口“请求方式”段时，退回接口总览表
    for block in blocks:
        if block.get("type") != "table":
            continue
        rows = block.get("rows") or []
        if _looks_like_interface_table(rows):
            operations.extend(_operation_from_table(rows))
    return operations


def _error_codes(parsed: dict) -> list[str]:
    blocks = parsed.get("ordered_blocks") or []
    text = "\n".join(_norm(block.get("text")) for block in blocks if block.get("type") == "paragraph")
    codes = re.findall(r"\b(?:SYS|HR|PAY)_\d{4}\b", text)
    # C1：错误码表行也计入 error_codes（保持与历史口径兼容）
    codes.extend(item["code"] for item in _business_error_codes(parsed))
    return list(dict.fromkeys(codes))


def _business_error_codes(parsed: dict) -> list[dict]:
    """从错误码表提取结构化业务错误码：{code, message}（C1：JSON 承载，不加列）。

    识别口径：表头含「错误码/错误编码/…」列；code 形如 PAY_2002 / SYS_1001 / 纯数字。
    """
    code_pattern = re.compile(r"^(?:[A-Z]{2,8}_\d{2,5}|\d{3,6})$")
    codes: list[dict] = []
    seen: set[str] = set()
    for block in parsed.get("ordered_blocks") or []:
        if block.get("type") != "table":
            continue
        rows = block.get("rows") or []
        if not rows:
            continue
        header = _row_cells(rows[0])
        code_idx = next(
            (index for index, cell in enumerate(header) if cell.lower() in {name.lower() for name in ERROR_CODE_HEADERS}),
            None,
        )
        if code_idx is None:
            continue
        msg_idx = _find_header(rows, DESC_HEADERS)
        if msg_idx is None and code_idx + 1 < len(header):
            msg_idx = code_idx + 1
        for row in rows[1:]:
            cells = _row_cells(row)
            if code_idx >= len(cells):
                continue
            code = cells[code_idx].strip()
            if not code_pattern.match(code) or code in seen:
                continue
            seen.add(code)
            message = cells[msg_idx] if msg_idx is not None and msg_idx < len(cells) else ""
            codes.append({"code": code, "message": message})
    return codes


def _raw_text(parsed: dict) -> str:
    parts: list[str] = []
    for block in parsed.get("ordered_blocks") or []:
        if block.get("type") == "paragraph":
            text = (block.get("text") or "").strip()
            if text:
                parts.append(text)
        else:
            for row in block.get("rows") or []:
                parts.append(" | ".join(str(cell) for cell in row))
    return "\n".join(parts)


def parse_docx_interface(
    db: Session,
    name: str,
    data: bytes,
    project_id: int | None = None,
    parsed: dict | None = None,
) -> tuple[Document, bool]:
    parsed = parsed or extractors.extract_docx(data)
    operations = parse_operations(parsed)
    if not operations:
        raise ValueError("未识别到接口定义：请确认文档包含“请求方式/请求路径”或接口总览表")

    content_hash = sha256(f"api-docx:{sha256_bytes(data)}")
    existing_query = select(Document).where(Document.content_hash == content_hash, Document.deleted_at.is_(None))
    if project_id is None:
        existing_query = existing_query.where(Document.project_id.is_(None))
    else:
        existing_query = existing_query.where(Document.project_id == project_id)
    existing = db.execute(existing_query).scalars().first()
    if existing is not None:
        return existing, True

    release_content_hash(db, content_hash)
    diagnosis = {
        "source": "docx_interface",
        "operation_count": len(operations),
        "params_total": sum(len(item["params"]) + len((item["body"].get("properties") or {})) for item in operations),
        "tables": len(parsed.get("tables") or []),
    }
    document = Document(
        name=name,
        fmt="docx",
        content_hash=content_hash,
        raw=_raw_text(parsed),
        diagnosis_report=diagnosis,
        doc_type="api_markdown",
        source_filename=name,
        size_bytes=len(data),
        meta={"operation_count": len(operations), "source": "docx_interface"},
        version=1,
        project_id=project_id,
    )
    db.add(document)
    db.flush()

    all_codes = _error_codes(parsed)
    business_codes = _business_error_codes(parsed)
    for operation in operations:
        method = operation["method"]
        path = operation["path"]
        auth_raw = operation["auth"]
        auth_required = auth_raw.startswith("是")
        if "渠道签名" in auth_raw:
            auth_mode = "channel_signature"
        elif auth_required:
            auth_mode = "user_token"
        else:
            auth_mode = "app_signature"
        issues = list(operation.get("issues") or [])
        if not operation["params"] and not operation["body"]:
            issues.append("缺少参数表，无法生成参数级用例")
        db.add(
            ApiSpec(
                document_id=document.id,
                spec_hash=sha256(f"{content_hash}:{method}:{path}"),
                method=method.lower(),
                path=path,
                operation_id=f"{method.lower()}_{path.strip('/').replace('/', '_').replace('{', '').replace('}', '')}"[:200],
                summary=operation["name"][:500],
                params_schema=operation["params"],
                request_body_schema={
                    "required": bool(operation["body"]),
                    "schema": operation["body"],
                    "content_type": "application/json",
                    "content_types": ["application/json"] if operation["body"] else [],
                },
                response_schema={},
                auth_required=auth_required,
                spec_missing={"issues": issues},
                responses={"200": {"schema": {}, "content_type": "application/json"}},
                security={
                    "required": auth_required,
                    "mode": auth_mode,
                    "schemes": {"bearer": {}} if auth_required else ({"channel_signature": {}} if auth_mode == "channel_signature" else {}),
                    "error_codes": all_codes,
                    "business_error_codes": business_codes,
                    "business_code_field": "code" if business_codes else "",
                    "common_error_code": "SYS_1001" if "SYS_1001" in all_codes else "",
                    "auth_error_code": "PAY_2002" if "PAY_2002" in all_codes else "",
                    "source": "docx_interface",
                },
                request_content_types=["application/json"] if operation["body"] else [],
                param_styles={},
                parse_issues=issues,
            )
        )

    db.add(
        DocumentVersion(
            document_id=document.id,
            version=1,
            content_hash=content_hash,
            raw=document.raw,
            parsed={
                "doc_type": "api_markdown",
                "source": "docx_interface",
                "specs": [
                    {"method": operation["method"], "path": operation["path"], "operation_id": operation["name"]}
                    for operation in operations
                ],
            },
            diagnosis=diagnosis,
        )
    )
    db.commit()
    db.refresh(document)
    return document, False
