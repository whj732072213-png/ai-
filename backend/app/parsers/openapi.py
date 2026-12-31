import json

import yaml
from openapi_spec_validator import validate
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.cache import sha256
from app.core.db import release_content_hash
from app.models import ApiSpec, Document, DocumentVersion

HTTP_METHODS = {"get", "post", "put", "delete", "patch", "head", "options", "trace"}


def load_spec(raw: str) -> dict:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ValueError("无效的 OpenAPI 文档")
    return data


def _lookup_ref(spec: dict, ref: str):
    if not ref.startswith("#/"):
        return None
    node = spec
    for part in ref[2:].split("/"):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def resolve_refs(spec: dict, node, issues: list | None = None, where: str = "", depth: int = 0, _seen=frozenset()):
    if depth > 12:
        if issues is not None:
            issues.append(f"{where}: $ref 递归过深")
        return {}
    if isinstance(node, dict):
        if "$ref" in node:
            ref = node["$ref"]
            if not str(ref).startswith("#/"):
                if issues is not None:
                    issues.append(f"{where}: 外部 $ref 不支持，已忽略 {ref}")
                return {}
            if ref in _seen:
                if issues is not None:
                    issues.append(f"{where}: $ref 递归过深（循环引用），生成输入不再展开")
                return {}
            target = _lookup_ref(spec, ref)
            if target is None:
                if issues is not None:
                    issues.append(f"{where}: $ref 未找到 {ref}")
                return {}
            # 深度预算只对 $ref 解引用递增（防环），普通嵌套不占预算
            return resolve_refs(spec, target, issues, where, depth + 1, _seen | {ref})
        return {key: resolve_refs(spec, value, issues, where, depth, _seen) for key, value in node.items()}
    if isinstance(node, list):
        return [resolve_refs(spec, item, issues, where, depth, _seen) for item in node]
    return node


def _merge_allof(base: dict, extra: dict) -> dict:
    merged = dict(base)
    properties = dict(merged.get("properties") or {})
    properties.update(extra.get("properties") or {})
    if properties:
        merged["properties"] = properties
    required = list(merged.get("required") or [])
    for item in extra.get("required") or []:
        if item not in required:
            required.append(item)
    if required:
        merged["required"] = required
    for key in ("oneOf", "anyOf"):
        if key in extra:
            merged[key] = list(merged.get(key) or []) + list(extra[key])
    for key, value in extra.items():
        if key in ("properties", "required", "oneOf", "anyOf", "allOf"):
            continue
        merged[key] = value
    return merged


def normalize_schema(spec: dict, schema, issues: list | None = None, where: str = "") -> dict:
    schema = resolve_refs(spec, schema or {}, issues, where)
    if not isinstance(schema, dict):
        return {}
    if schema.get("allOf"):
        base: dict = {}
        for sub in schema.get("allOf") or []:
            base = _merge_allof(base, normalize_schema(spec, sub, issues, where))
        # 自身层级的 properties 与 allOf 分支合并（而不是整体覆盖丢字段）
        own = {key: value for key, value in schema.items() if key != "allOf"}
        schema = _merge_allof(base, own)
    if schema.get("oneOf"):
        schema = {**schema, "oneOf": [normalize_schema(spec, sub, issues, where) for sub in schema["oneOf"]]}
    if schema.get("anyOf"):
        schema = {**schema, "anyOf": [normalize_schema(spec, sub, issues, where) for sub in schema["anyOf"]]}
    return schema


def iter_operations(spec: dict):
    for path, item in spec.get("paths", {}).items():
        if not isinstance(item, dict):
            continue
        path_params = item.get("parameters", [])
        for method, op in item.items():
            if method.lower() not in HTTP_METHODS or not isinstance(op, dict):
                continue
            yield path, method.lower(), op, path_params


def _body_schema(spec: dict, op: dict, issues: list, tag: str) -> dict:
    empty = {"required": False, "schema": {}, "content_type": "", "content_types": []}
    request_body = op.get("requestBody")
    if not request_body:
        return empty
    request_body = resolve_refs(spec, request_body, issues, tag)
    if not isinstance(request_body, dict):
        issues.append(f"{tag}: requestBody 结构非法，已忽略")
        return empty
    content = request_body.get("content") or {}
    if not isinstance(content, dict):
        issues.append(f"{tag}: requestBody.content 结构非法，已忽略")
        return empty
    content_types = list(content.keys())
    media = next((m for m in content if "json" in m), None)
    if media is None and content_types:
        media = next((m for m in content_types if "multipart/form-data" in m), content_types[0])
    schema = normalize_schema(spec, (content.get(media) or {}).get("schema", {}), issues, tag) if media else {}
    return {
        "required": bool(request_body.get("required")),
        "schema": schema,
        "content_type": media or "",
        "content_types": content_types,
    }


def response_validation_schema(spec, schema, issues=None, where=""):
    """响应保留局部引用图；每个定义只保存一次，递归结构仍可真正校验。"""
    definitions = {}
    names = {}

    def convert(node, inline=False, stack=frozenset()):
        if isinstance(node, list):
            return [convert(item, False, stack) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            ref = node["$ref"]
            target = _lookup_ref(spec, ref) if isinstance(ref, str) else None
            if target is None:
                if issues is not None:
                    issues.append(f"{where}: 外部 $ref 不支持或 $ref 未找到 {ref}")
                return {}
            if inline and ref not in stack:
                return convert({**target, **{k:v for k,v in node.items() if k != "$ref"}}, True, stack | {ref})
            if ref not in names:
                name = f"schema_{len(names)}"
                names[ref] = name
                definitions[name] = {}  # 在递归前登记身份
                definitions[name] = convert(target, True, stack | {ref})
            return {"$ref": f"#/$defs/{names[ref]}", **{k:convert(v) for k,v in node.items() if k != "$ref"}}
        result = {k:convert(v, False, stack) for k,v in node.items() if k != "allOf"}
        if node.get("allOf"):
            base = {}
            for part in node["allOf"]:
                base = _merge_allof(base, convert(part, True, stack))
            result = _merge_allof(base, result)
        return result

    result = convert(schema or {}, True)
    if not isinstance(result, dict):
        return {}
    if definitions:
        result["$defs"] = {**(result.get("$defs") or {}), **definitions}
    return result


def _resolve_container(spec, value, issues, tag):
    # requestBody/response/parameter 的引用只解容器，不递归展开内部Schema。
    seen = set()
    while isinstance(value, dict) and "$ref" in value:
        ref = value["$ref"]
        if ref in seen or _lookup_ref(spec, ref) is None:
            issues.append(f"{tag}: $ref 无效或循环")
            return {}
        seen.add(ref)
        value = {**_lookup_ref(spec, ref), **{k:v for k,v in value.items() if k != "$ref"}}
    return value


def _responses(spec: dict, op: dict, issues: list, tag: str) -> dict:
    result: dict = {}
    for code, response in (op.get("responses") or {}).items():
        response = _resolve_container(spec, response, issues, tag)
        if not isinstance(response, dict):
            issues.append(f"{tag} {code}: 响应结构非法，已忽略")
            continue
        content = response.get("content") or {}
        if not isinstance(content, dict):
            issues.append(f"{tag} {code}: 响应 content 结构非法，已忽略")
            continue
        media = next((m for m in content if "json" in m), next(iter(content), "")) if content else ""
        schema = response_validation_schema(spec, (content.get(media) or {}).get("schema", {}), issues, f"{tag} {code}") if media else {}
        result[str(code)] = {
            "description": response.get("description", ""),
            "content_type": media,
            "schema": schema,
        }
    return result


def _params_schema(spec: dict, params: list, issues: list, tag: str) -> tuple[dict, dict]:
    result: dict = {}
    styles: dict = {}
    for param in params:
        param = resolve_refs(spec, param, issues, tag)
        if not isinstance(param, dict):
            issues.append(f"{tag}: 参数结构非法，已忽略")
            continue
        name = param.get("name")
        location = param.get("in")
        if not name or not location:
            continue
        key = f"{location}.{name}"
        result[key] = {
            "required": bool(param.get("required")),
            "schema": normalize_schema(spec, param.get("schema", {}), issues, f"{tag} {key}"),
            "example": param.get("example"),
        }
        styles[key] = {"style": param.get("style"), "explode": param.get("explode")}
    return result, styles


def _security(spec: dict, op: dict) -> tuple[dict, bool]:
    schemes = (spec.get("components") or {}).get("securitySchemes") or {}
    raw = op.get("security") if "security" in op else spec.get("security")
    names: list[str] = []
    for requirement in raw or []:
        if isinstance(requirement, dict):
            for name in requirement:
                if name not in names:
                    names.append(name)
    resolved: dict = {}
    for name in names:
        scheme = resolve_refs(spec, schemes.get(name, {}))
        if isinstance(scheme, dict):
            resolved[name] = scheme
    return {"required": bool(raw), "schemes": resolved}, bool(raw)


def _spec_missing(op: dict, params_schema: dict, body: dict) -> dict:
    issues = []
    if not op.get("operationId"):
        issues.append("operationId 缺失")
    if not op.get("responses"):
        issues.append("responses 缺失")
    if body.get("required") and not body.get("schema"):
        issues.append("requestBody schema 缺失")
    for key, meta in params_schema.items():
        if not meta.get("schema"):
            issues.append(f"参数 {key} 无 schema")
    return {"issues": issues}


def extract_api_specs(spec: dict) -> list[dict]:
    results: list[dict] = []
    for path, method, op, path_params in iter_operations(spec):
        tag = f"{method.upper()} {path}"
        issues: list[str] = []
        if not op.get("operationId"):
            issues.append("operationId 缺失，已自动生成")
        params_schema, param_styles = _params_schema(
            spec, list(path_params) + list(op.get("parameters", [])), issues, tag
        )
        body = _body_schema(spec, op, issues, tag)
        responses = _responses(spec, op, issues, tag)
        security, auth_required = _security(spec, op)
        if not responses:
            issues.append("responses 缺失")
        response_schema: dict = {}
        for code in sorted(responses):
            if str(code).startswith("2"):
                response_schema = responses[str(code)].get("schema", {})
                break
        if not response_schema and responses:
            issues.append("无 2xx 响应 schema")
        operation_id = op.get("operationId") or f"{method}_{path.strip('/').replace('/', '_') or 'root'}"
        results.append(
            {
                "method": method,
                "path": path,
                "operation_id": operation_id,
                "summary": (op.get("summary") or op.get("description") or "")[:500],
                "params_schema": params_schema,
                "request_body_schema": body,
                "response_schema": response_schema,
                "auth_required": auth_required,
                "spec_missing": _spec_missing(op, params_schema, body),
                "responses": responses,
                "security": security,
                "request_content_types": body.get("content_types", []),
                "param_styles": param_styles,
                "parse_issues": issues,
            }
        )
    return results


def diagnose(spec: dict) -> dict:
    missing, warnings = [], []
    version = str(spec.get("openapi") or spec.get("swagger") or "")
    valid = False
    try:
        validate(spec)
        valid = version.startswith("3.")
    except Exception as exc:
        warnings.append(f"OpenAPI 校验未通过: {str(exc)[:200]}")
    if not spec.get("paths"):
        warnings.append("paths 为空")
    if version.startswith("3.1"):
        warnings.append("OpenAPI 3.1 按兼容模式解析")
    if spec.get("webhooks"):
        warnings.append("webhooks 暂不解析")
    for path, method, op, _ in iter_operations(spec):
        tag = f"{method.upper()} {path}"
        if not op.get("operationId"):
            missing.append(f"{tag}: operationId 缺失")
        if not op.get("responses"):
            missing.append(f"{tag}: responses 缺失")
    return {
        "is_valid_openapi3": valid,
        "version": version,
        "title": (spec.get("info") or {}).get("title", ""),
        "servers": [s.get("url") for s in spec.get("servers", []) if isinstance(s, dict)],
        "missing": missing,
        "warnings": warnings,
    }


def parse_document(
    db: Session, name: str, raw: str, project_id: int | None = None, *, scope_unassigned: bool = False
) -> tuple[Document, bool]:
    """解析器保留旧的全局查重调用；统一摄取入口显式把 None 限定为未归属域。"""
    content_hash = sha256(raw)
    existing_query = select(Document).where(
        Document.content_hash == content_hash, Document.deleted_at.is_(None)
    )
    if project_id is not None or scope_unassigned:
        existing_query = existing_query.where(Document.project_id == project_id)
    # 迁移 0007 去掉了 content_hash 唯一约束：多行时取第一条，不再抛 MultipleResultsFound 500
    existing = db.execute(existing_query).scalars().first()
    if existing is not None:
        return existing, True
    release_content_hash(db, content_hash)

    spec = load_spec(raw)
    report = diagnose(spec)
    doc = Document(
        name=name,
        fmt="openapi",
        content_hash=content_hash,
        raw=raw,
        diagnosis_report=report,
        doc_type="openapi",
        source_filename=name,
        size_bytes=len(raw.encode("utf-8")),
        meta={"version": report.get("version")},
        version=1,
        project_id=project_id,
    )
    db.add(doc)
    db.flush()

    # 结构非法的 OpenAPI 不应让整条摄取链路 500：解析失败降级为诊断报告
    try:
        specs = extract_api_specs(spec)
    except Exception as exc:  # noqa: BLE001
        specs = []
        warnings = list(report.get("warnings") or []) + [f"接口解析失败（已跳过接口）: {str(exc)[:200]}"]
        # 不原地修改 report（JSON 列对同对象不产生 UPDATE），用解包构建新字典
        report = {**report, "warnings": warnings}
        doc.diagnosis_report = report
    for item in specs:
        db.add(
            ApiSpec(
                document_id=doc.id,
                spec_hash=sha256(f"{content_hash}:{item['method']}:{item['path']}"),
                **item,
            )
        )
    db.add(
        DocumentVersion(
            document_id=doc.id,
            version=1,
            content_hash=content_hash,
            raw=raw,
            parsed={"doc_type": "openapi", "specs": [{k: item[k] for k in ("method", "path", "operation_id")} for item in specs]},
            diagnosis=report,
        )
    )

    db.commit()
    db.refresh(doc)
    return doc, False
