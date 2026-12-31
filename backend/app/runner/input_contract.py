"""Per-run input checks without storing executable requests or credentials.

The private HMAC key lives only for the parent/child process lifetime. Evidence
files hold identifiers and keyed digests; a restarted process never resumes a
run using mutable database rows without its original input contract.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
from pathlib import Path

from app.core.conflict import obj_has_unresolved

_LOCK = threading.Lock()
_CONTRACTS: dict[int, tuple[str, str]] = {}


class InputContractError(RuntimeError):
    pass


def _json(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _digest(value, key: str) -> str:
    return hmac.new(bytes.fromhex(key), _json(value), hashlib.sha256).hexdigest()


def case_digest(case, key: str) -> str:
    if case is None:
        return _digest(None, key)
    return _digest({
        field: getattr(case, field) for field in (
            "id", "version", "name", "request", "assertions", "level", "source_ref",
            "status", "case_type", "project_id", "stale", "deleted_at",
        )
    } | {"unresolved_conflict": obj_has_unresolved(case)}, key)


def target_id(base_url: str) -> str:
    """Public address identity only. Never include authentication material in this snapshot."""
    return hashlib.sha256(base_url.encode("utf-8")).hexdigest()


def environment_digest(environment, key: str) -> str:
    if environment is None:
        return _digest(None, key)
    return _digest({
        field: getattr(environment, field) for field in (
            "id", "project_id", "base_url", "static_token", "allow_hosts", "timeout",
            "max_response_bytes", "deleted_at", "isolation_tag",
        )
    }, key)


def requires_write(request: dict) -> bool:
    headers = request.get("headers") or {}
    return (str(request.get("method") or "GET").upper() not in ("GET", "OPTIONS", "HEAD")
            or any(str(k).lower() in ("x-http-method-override", "x-method-override", "x-http-method")
                   for k in headers)
            or "_method" in (request.get("query") or {}))


def write_denied(case, environment) -> bool:
    return requires_write(case.request or {}) and (not environment or environment.isolation_tag != "isolated")


def create_contract(execution, cases, environment, directory: Path, inputs=None, probe=None) -> None:
    key = secrets.token_hex(32)
    payload = {
        "schema_version": 1,
        "execution_mode": execution.execution_mode or "independent",
        "execution_id": execution.id,
        "project_id": execution.project_id,
        "environment_id": execution.environment_id,
        "environment_digest": environment_digest(environment, key),
        "cases": [{"id": case.id, "version": case.version, "digest": case_digest(case, key)} for case in cases],
    }
    if inputs is not None:
        payload["candidate_digest"] = _digest(execution.candidate_binding, key)
        by_id = {item["id"]: item for item in inputs}
        if probe is not None:
            payload["probe"] = {"id": probe.id, "digest": case_digest(probe, key)}
        for item in payload["cases"] + ([payload["probe"]] if probe is not None else []):
            item["upstream"] = {k: v for k, v in by_id[item["id"]].items()
                                if k not in ("id", "version", "digest")}
    payload["signature"] = _digest(payload, key)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"input-contract-{secrets.token_hex(12)}.json"
    # O_EXCL avoids overwriting historical evidence, including runs from a
    # different isolated database that happen to have the same numeric ID.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, sort_keys=True)
    with _LOCK:
        _CONTRACTS[execution.id] = (str(path.resolve()), key)


def subprocess_fields(execution_id: int) -> dict[str, str]:
    with _LOCK:
        contract = _CONTRACTS.get(execution_id)
    if contract is None:
        return {}
    path, key = contract
    return {"ATP_RUN_INPUT_MANIFEST": path, "ATP_RUN_INPUT_KEY": key}


def forget(execution_id: int) -> None:
    with _LOCK:
        _CONTRACTS.pop(execution_id, None)


def load_contract(execution, path: str, key: str) -> dict:
    try:
        if not path or len(key) != 64:
            raise ValueError("missing contract")
        with open(path, encoding="utf-8") as stream:
            payload = json.load(stream)
        signature = payload.pop("signature")
        if not hmac.compare_digest(signature, _digest(payload, key)):
            raise ValueError("invalid signature")
        if (
            payload["schema_version"] != 1
            or payload["execution_id"] != execution.id
            or payload["project_id"] != execution.project_id
            or payload.get("execution_mode", "independent") != (execution.execution_mode or "independent")
            or payload["environment_id"] != execution.environment_id
            or [item["id"] for item in payload["cases"]] != (execution.case_ids or [])
        ):
            raise ValueError("input identity changed")
        return payload
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        # Do not include paths, payloads or keys in pytest collection output.
        raise InputContractError("执行输入校验文件缺失或无效，未发送请求；请重新发起执行") from None


def dispatch_error(execution, case, environment, contract: dict, key: str, project=None, *, probing=False) -> str | None:
    if execution is None or execution.status != "running":
        return "执行已取消或结束，未发送请求"
    binding = getattr(execution, "candidate_binding", None)
    if (binding is not None or "candidate_digest" in contract) and (
            not binding or contract.get("candidate_digest") != _digest(binding, key)):
        return "执行清单已变化，未发送请求；请重新预演"
    if (execution.case_ids or []) != [item["id"] for item in contract["cases"]]:
        return "执行步骤顺序已变化，未发送请求；请重新预演"
    if (execution.execution_mode or "independent") != contract.get("execution_mode", "independent"):
        return "执行模式已变化，未发送请求；请重新发起执行"
    if execution.project_id != contract["project_id"] or execution.environment_id != contract["environment_id"]:
        return "执行归属已变化，未发送请求；请重新发起执行"
    if contract["project_id"] is not None and (project is None or project.status != "active"):
        return "执行项目不存在或已归档，未发送请求"
    if environment_digest(environment, key) != contract["environment_digest"]:
        return "执行环境已变化，未发送请求；请重新确认环境并执行"
    candidates = [contract["probe"]] if probing else contract["cases"]
    expected = next((item for item in candidates if case is not None and item["id"] == case.id), None)
    if expected is None or case_digest(case, key) != expected["digest"]:
        return "用例内容或审核状态已变化，未发送请求；请重新预览并执行"
    if write_denied(case, environment):
        return "目标未确认可写隔离，未发送请求"
    return None
