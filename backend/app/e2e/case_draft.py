"""方案 57 迭代 1：已审核功能用例 → E2E 场景草稿。

设计边界（务必保持）：
- 只生成 draft；不 approve、不执行、不自动改写历史资产；
- 来源字段只由服务端推导；客户端不能伪造；
- 断言/清理缺失时只标 incomplete，不生成占位断言/模板清理；
- 迭代 1 只产生 acknowledged（人工确认），永不产生 verified（浏览器验证属迭代 2）；
- 无 AI Key / LLM 失败走规则降级，不中断整批。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

from pydantic import BaseModel, Field
from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.testpoint.requirement_rules import semantic_approval_blocked
from app.core import fingerprint
from app.core.version_snapshots import web_scenario
from app.core.audit import record as audit_record
from app.core.llm_client import call_structured
from app.core.prompt import functional_case_e2e_prompt, get_prompt_version
from app.core.url_guard import METADATA_HOSTS
from app.e2e.validation import (
    web_origin,
    ACTIONS,
    ALWAYS_WRITE_ACTIONS,
    STEP_FIELDS_BASE,
    STEP_FIELDS_GLOBAL,
    TARGET_REQUIRED_ACTIONS,
    compute_requires_write,
    scenario_has_assertion,
    validate_scenario_steps,
)
from app.models import (
    AiJob,
    BusinessRule,
    E2EEnvironment,
    E2ERun,
    E2EScenario,
    E2EScenarioVersion,
    E2ESuite,
    Requirement,
    TestCase,
    TestPoint,
)

MAX_ITEMS = 20
MAX_STEPS = 20
MAX_META_BYTES = 32 * 1024
SENSITIVE_KEYS = ("password", "passwd", "token", "secret", "api_key", "apikey", "authorization", "cookie")
GENERIC_ASSERTIONS = {"结果", "成功", "完成", "通过", "保存成功", "操作成功", "正常"}
AI_SOURCE_TYPES = {"requirement_ai", "testcase_ai", "source_scan"}
UPSTREAM_WARN_STATUSES = {"draft", "needs_review"}
UPSTREAM_HARD_STATUSES = {"rejected", "stale", "deleted"}
DIMENSIONS = ("locator", "assertion", "cleanup", "navigation")


class DraftError(Exception):
    """可读的生成/校验错误（code 供 API 机器读取）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


class CaseDraftStep(BaseModel):
    action: str
    url: str | None = None
    target: dict | None = None
    value: str | None = None
    expected: str | int | None = None
    exact: bool | None = None
    state: str | None = None


class CaseDraft(BaseModel):
    name: str
    module: str = ""
    description: str = ""
    priority: str = "P1"
    steps: list[CaseDraftStep] = Field(default_factory=list)
    cleanup_steps: list[CaseDraftStep] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)
    risk_notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- 基础工具


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _text(value: Any) -> str:
    return str(value or "").strip()


def _norm(value: str) -> str:
    return " ".join(_text(value).lower().split())


def case_content_hash(case: TestCase) -> str:
    """来源用例内容指纹（不是 TestCase.fingerprint；后者不含 steps/expected）。"""
    return fingerprint.build(
        {
            "kind": "e2e_source_case",
            "name": case.name,
            "preconditions": case.preconditions or [],
            "steps": case.steps or [],
            "test_data": case.test_data or {},
            "expected_result": case.expected_result or "",
            "level": case.level,
            "module_name": case.module_name,
            "project_id": case.project_id,
            "requirement_id": case.requirement_id,
            "test_point_id": case.test_point_id,
            "case_type": case.case_type,
        }
    )


def _step_hash(step: dict) -> str:
    return fingerprint.build({"step": step})


def _effective_project(db: Session, case: TestCase) -> int | None:
    if case.project_id is not None:
        return case.project_id
    point = db.get(TestPoint, case.test_point_id) if case.test_point_id else None
    if point is not None and point.project_id is not None:
        return point.project_id
    requirement = db.get(Requirement, case.requirement_id) if case.requirement_id else None
    if requirement is not None and requirement.project_id is not None:
        return requirement.project_id
    return None


def _source_type_for(scenario: E2EScenario) -> str:
    if scenario.source_type:
        return scenario.source_type
    if scenario.source == "ai":
        return "requirement_ai" if scenario.requirement_id else "ai_unknown"
    return "manual"


def source_type_of(scenario: E2EScenario) -> str:
    return _source_type_for(scenario)


def is_ai_scenario(scenario: E2EScenario) -> bool:
    return (
        scenario.source == "ai"
        or _source_type_for(scenario) in AI_SOURCE_TYPES
        or legacy_ai_unverified(scenario)
    )


def legacy_ai_unverified(scenario: E2EScenario) -> bool:
    """旧 AI 草稿派生标记：不写库。

    现有前端 AI 导入曾漏传 source，旧行可能是 manual；用 code 前缀 + requirement_id 兜底。
    """
    if scenario.source_type or scenario.source_test_case_id or scenario.source_meta:
        return False
    if scenario.source == "ai":
        return True
    code = (scenario.code or "").strip()
    if code.startswith("AUTO-"):
        return True
    return code.startswith("AI-") and scenario.requirement_id is not None


# ---------------------------------------------------------------- 来源状态


def _status_of(obj, attr: str = "review_status") -> str:
    if obj is None:
        return "deleted"
    if getattr(obj, "deleted_at", None) is not None:
        return "deleted"
    if getattr(obj, "stale", False):
        return "stale"
    return getattr(obj, attr, "") or "draft"


def _source_context(db: Session, case: TestCase):
    point = db.get(TestPoint, case.test_point_id) if case.test_point_id else None
    requirement = db.get(Requirement, case.requirement_id) if case.requirement_id else None
    if requirement is None and point is not None and point.requirement_id:
        requirement = db.get(Requirement, point.requirement_id)
    return point, requirement


def _source_snapshot(db: Session, case: TestCase, point: TestPoint | None, requirement: Requirement | None) -> dict:
    return {
        "requirement_id": requirement.id if requirement is not None else None,
        "test_point_id": point.id if point is not None else None,
        "test_case_id": case.id,
        "requirement_status": _status_of(requirement),
        "test_point_status": _status_of(point),
        "test_case_status": _status_of(case, "status"),
        "captured_at": _now_iso(),
    }


def source_status_changes(db: Session, scenario: E2EScenario) -> list[dict]:
    """比较 source_snapshot 与当前状态；只比较存在来源链的 AI 场景。"""
    meta = scenario.source_meta or {}
    snapshot = meta.get("source_snapshot") or {}
    if not snapshot or not is_ai_scenario(scenario):
        return []
    changes: list[dict] = []
    case = db.get(TestCase, scenario.source_test_case_id) if scenario.source_test_case_id else None
    point = db.get(TestPoint, snapshot.get("test_point_id")) if snapshot.get("test_point_id") else None
    requirement = db.get(Requirement, snapshot.get("requirement_id")) if snapshot.get("requirement_id") else None
    current: dict[str, str] = {}
    if snapshot.get("requirement_id"):
        current["requirement_status"] = _status_of(requirement)
    if snapshot.get("test_point_id"):
        current["test_point_status"] = _status_of(point)
    if scenario.source_test_case_id is not None:
        current["test_case_status"] = _status_of(case, "status") if case is not None else "deleted"
    for key, value in current.items():
        old = snapshot.get(key)
        if old is not None and old != value:
            changes.append({"field": key, "from": old, "to": value})
    if snapshot.get("requirement_id") != scenario.requirement_id:
        changes.append({"field": "requirement_id", "from": snapshot.get("requirement_id"), "to": scenario.requirement_id})
    if snapshot.get("test_point_id") != scenario.source_test_point_id:
        changes.append({"field": "test_point_id", "from": snapshot.get("test_point_id"), "to": scenario.source_test_point_id})
    if snapshot.get("test_case_id") is not None and snapshot.get("test_case_id") != scenario.source_test_case_id:
        changes.append({"field": "test_case_id", "from": snapshot.get("test_case_id"), "to": scenario.source_test_case_id})
    if scenario.source_test_case_id is not None:
        if case is None or case.deleted_at is not None:
            changes.append({"field": "test_case", "from": snapshot.get("test_case_id"), "to": "deleted"})
    return changes


# ---------------------------------------------------------------- URL 安全


def _env_origins(env: E2EEnvironment | None) -> set[str]:
    if env is None:
        return set()
    values = [env.base_url] + list(env.allow_origins or [])
    return {origin for origin in (web_origin(v) for v in values if v) if origin}


def _has_path_traversal(value: str) -> bool:
    decoded = unquote(value)
    return any(part == ".." for part in decoded.replace("\\", "/").split("/"))


def classify_navigation(value: str, env: E2EEnvironment | None) -> dict:
    """返回 {value, policy, unverified}；不安全时抛 DraftError。"""
    raw = _text(value)
    if not raw:
        raise DraftError("NAVIGATION_INVALID_URL", "导航地址为空")
    if len(raw) > 2048:
        raise DraftError("NAVIGATION_INVALID_URL", "导航地址过长（>2048）")
    if any(ord(ch) < 32 for ch in raw) or "\\" in raw:
        raise DraftError("NAVIGATION_INVALID_URL", "导航地址含控制字符或反斜杠")
    lowered = raw.lower()
    if lowered.startswith("//"):
        raise DraftError("NAVIGATION_PROTOCOL_RELATIVE_FORBIDDEN", "不允许协议相对地址（//host）")
    if raw.startswith("${base_url}"):
        if env is None:
            raise DraftError("ENVIRONMENT_REQUIRED_FOR_VARIABLE_URL", "URL 使用 ${base_url} 时必须选择环境")
        rest = raw[len("${base_url}"):]
        base = env.base_url if env.base_url.endswith("/") else env.base_url + "/"
        resolved = urljoin(base, rest.lstrip("/"))
        parsed = urlsplit(resolved)
        if web_origin(resolved) != web_origin(env.base_url):
            raise DraftError("NAVIGATION_ORIGIN_NOT_ALLOWED", "变量 URL 解析后不在环境 base_url 范围内")
        path = parsed.path or "/"
        if _has_path_traversal(path):
            raise DraftError("NAVIGATION_PATH_TRAVERSAL", "导航地址包含路径穿越")
        return {"value": path + (("?" + parsed.query) if parsed.query else "") + (("#" + parsed.fragment) if parsed.fragment else ""), "policy": "base_url_normalized", "unverified": False}
    if raw.startswith("/"):
        if _has_path_traversal(raw):
            raise DraftError("NAVIGATION_PATH_TRAVERSAL", "导航地址包含路径穿越")
        return {"value": raw, "policy": "relative", "unverified": False}
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        raise DraftError("NAVIGATION_PROTOCOL_FORBIDDEN", f"不允许的 URL 协议: {parsed.scheme or '无'}")
    if parsed.username or parsed.password:
        raise DraftError("NAVIGATION_USERINFO_FORBIDDEN", "URL 不允许携带 userinfo")
    host = (parsed.hostname or "").strip().lower()
    if host in METADATA_HOSTS:
        raise DraftError("NAVIGATION_ORIGIN_NOT_ALLOWED", "云元数据地址不允许作为导航目标")
    if _has_path_traversal(parsed.path or "/"):
        raise DraftError("NAVIGATION_PATH_TRAVERSAL", "导航地址包含路径穿越")
    origin = web_origin(raw)
    if env is None:
        return {"value": raw, "policy": "absolute_no_env", "unverified": True}
    if origin not in _env_origins(env):
        raise DraftError("NAVIGATION_ORIGIN_NOT_ALLOWED", f"绝对 URL 不在环境允许域名内: {origin}")
    if origin == web_origin(env.base_url):
        return {"value": (parsed.path or "/") + (("?" + parsed.query) if parsed.query else "") + (("#" + parsed.fragment) if parsed.fragment else ""), "policy": "absolute_allowed", "unverified": False}
    return {"value": raw, "policy": "absolute_allowed", "unverified": False}


def _apply_url_policy(steps: list[dict], env: E2EEnvironment | None) -> tuple[list[dict], list[str], bool]:
    out: list[dict] = []
    policies: list[str] = []
    unverified = False
    for step in steps:
        item = dict(step)
        action = item.get("action")
        if action == "navigate":
            result = classify_navigation(item.get("url") or "", env)
            item["url"] = result["value"]
            policies.append(result["policy"])
            unverified = unverified or result["unverified"]
        elif action == "assert_url":
            result = classify_navigation(item.get("expected") or "", env)
            item["expected"] = result["value"]
            policies.append(result["policy"])
            unverified = unverified or result["unverified"]
        out.append(item)
    return out, policies, unverified


def initialize_ai_source(db: Session, scenario: E2EScenario) -> None:
    """服务端初始化旧/新 AI 导入的来源元数据；不覆盖已有来源。"""
    if scenario.source != "ai":
        return
    was_legacy = legacy_ai_unverified(scenario)
    meta = dict(scenario.source_meta or {})
    if scenario.source_type is None:
        scenario.source_type = "requirement_ai" if scenario.requirement_id else "ai_unknown"
    requirement = db.get(Requirement, scenario.requirement_id) if scenario.requirement_id else None
    snapshot = {
        "requirement_id": scenario.requirement_id,
        "test_point_id": scenario.source_test_point_id,
        "test_case_id": scenario.source_test_case_id,
        "requirement_status": _status_of(requirement) if requirement is not None else "not_applicable",
        "test_point_status": "not_applicable",
        "test_case_status": "not_applicable",
        "captured_at": _now_iso(),
    }
    if not meta:
        meta = {
            "meta_version": 2,
            "generator": "legacy_import",
            "degraded": False,
            "generated_at": _now_iso(),
            "prompt_version": "",
            "source_snapshot": snapshot,
            "verification": _verification_defaults(scenario),
            "cleanup_origin": "ai" if scenario.cleanup_steps else "none",
            "mapping_status": "unknown",
            "assertion_unverified": False,
            "meta_truncated": False,
            "uncertainties": [],
            "risk_notes": ["由旧 AI 导入路径创建，验证状态需人工确认"] if was_legacy else [],
            "step_sources": [],
            "navigation_policies": [],
        }
        meta["verification"] = _verification_defaults(scenario)
        scenario.source_meta = _trim_meta(meta)
    elif not meta.get("source_snapshot"):
        meta["source_snapshot"] = snapshot
        scenario.source_meta = meta


# ---------------------------------------------------------------- 生成


def _safe_test_data(case: TestCase) -> dict:
    data = case.test_data or {}
    if not isinstance(data, dict):
        return {}
    safe = {}
    for key, value in list(data.items())[:20]:
        key_text = str(key)
        if any(token in key_text.lower() for token in SENSITIVE_KEYS):
            safe[key_text] = "***"
        else:
            safe[key_text] = value
    return safe


def _case_context(case: TestCase, point: TestPoint | None, requirement: Requirement | None, rules: list[BusinessRule]) -> str:
    rules_text = "\n".join(f"- {r.name or ''}: {(r.description or '')[:200]}" for r in rules[:10])
    return (
        f"需求标题: {requirement.title if requirement else '无'}\n"
        f"需求描述: {(requirement.description if requirement else '')[:500]}\n"
        f"测试点: {point.title if point else '无'}\n"
        f"测试点预期: {(point.expected_behavior if point else '')[:300]}\n"
        f"用例标题: {case.name}\n"
        f"场景类型: {case.scenario_type or 'positive'}\n"
        f"前置条件: {case.preconditions or []}\n"
        f"步骤: {case.steps or []}\n"
        f"测试数据（敏感值已脱敏）: {_safe_test_data(case)}\n"
        f"预期结果: {case.expected_result or ''}\n"
        f"关联规则:\n{rules_text or '无'}\n"
    )


def _sanitize_step(step: dict) -> dict:
    action = _text(step.get("action"))
    if action not in ACTIONS:
        return {}
    allowed = STEP_FIELDS_BASE.get(action, set()) | STEP_FIELDS_GLOBAL
    data = {k: v for k, v in step.items() if k in allowed and v is not None}
    data["action"] = action
    return data


def _valid_step_dicts(raw: list[CaseDraftStep], *, phase: str) -> tuple[list[dict], list[str]]:
    items: list[dict] = []
    notes: list[str] = []
    for index, item in enumerate(raw[:MAX_STEPS], start=1):
        data = _sanitize_step(item.model_dump(exclude_none=True))
        if not data:
            notes.append(f"{phase}第 {index} 步动作不支持，已跳过")
            continue
        errors = validate_scenario_steps([data])
        if errors:
            notes.append(f"{phase}第 {index} 步结构非法，已跳过：{errors[0]}")
            continue
        items.append(data)
    return items, notes


def _quoted(text: str) -> str | None:
    for pattern in (r"「([^」]{1,80})」", r"“([^”]{1,80})”", r"\"([^\"]{1,80})\"", r"`([^`]{1,80})`"):
        match = re.search(pattern, text or "")
        if match:
            return match.group(1).strip()
    return None


def _rule_steps(case: TestCase) -> tuple[list[dict], list[str], list[str]]:
    """规则降级：只从用例步骤文本提取明确动作，不补断言/清理。"""
    steps: list[dict] = []
    uncertainties: list[str] = []
    risks: list[str] = []
    for index, raw in enumerate(case.steps or [], start=1):
        text = _text(raw)
        if not text:
            continue
        quoted = _quoted(text)
        if re.search(r"(打开|进入|访问|跳转|导航)", text):
            match = re.search(r"(/[A-Za-z0-9_\-./]+)", text)
            url = match.group(1) if match else "/"
            if not match:
                uncertainties.append(f"用例步骤 {index} 未给出页面路径，已用 / 占位")
            steps.append({"action": "navigate", "url": url})
        elif re.search(r"(点击|点选|单击|点一下)", text):
            name = quoted or re.sub(r"^(点击|点选|单击|点一下)", "", text).strip("，。；; ")
            if not name:
                uncertainties.append(f"用例步骤 {index} 未给出按钮/链接文案，未能生成点击步骤")
                continue
            role = "link" if "链接" in text else "button"
            steps.append({"action": "click", "target": {"type": "role", "role": role, "name": name[:80]}})
        elif re.search(r"(输入|填写|录入|填入)", text):
            name = quoted or "输入框"
            values = [v for v in (case.test_data or {}).values() if isinstance(v, str) and v.strip()]
            value = values[0] if values else "${rand:6}"
            if not values:
                uncertainties.append(f"用例步骤 {index} 无测试数据，已用随机值占位")
            steps.append({"action": "fill", "target": {"type": "label", "name": name[:80]}, "value": str(value)[:200]})
        elif re.search(r"(选择|下拉)", text):
            name = quoted or "选项"
            values = [v for v in (case.test_data or {}).values() if isinstance(v, str) and v.strip()]
            value = values[0] if values else "选项"
            steps.append({"action": "select_option", "target": {"type": "label", "name": name[:80]}, "value": str(value)[:200]})
        elif re.search(r"(断言|验证|应显示|应出现|检查|看到)", text):
            expected = quoted
            if not expected:
                match = re.search(r"(?:显示|出现|看到|提示)([^，。；;]{1,60})", text)
                expected = match.group(1).strip() if match else ""
            if expected:
                steps.append({"action": "assert_text", "target": {"type": "text", "name": expected[:80]}, "expected": expected[:200]})
            else:
                uncertainties.append(f"用例步骤 {index} 的断言缺少可观察文本，未生成断言")
        elif re.search(r"(等待|刷新|重新加载)", text):
            steps.append({"action": "reload"} if "刷新" in text or "重新加载" in text else {"action": "wait_for", "target": {"type": "text", "name": quoted or "页面"}, "state": "visible"})
        else:
            uncertainties.append(f"用例步骤 {index} 未识别为可执行动作，需人工补充：{text[:80]}")
    if not steps:
        steps = [{"action": "navigate", "url": "/"}]
        risks.append("用例步骤未能映射为可执行动作，仅生成导航占位")
    return steps[:MAX_STEPS], uncertainties[:10], risks[:10]


def _llm_steps(case: TestCase, point: TestPoint | None, requirement: Requirement | None, rules: list[BusinessRule]) -> tuple[CaseDraft | None, bool]:
    try:
        system, user = functional_case_e2e_prompt(_case_context(case, point, requirement, rules))
        draft, _cache = call_structured(
            system,
            user,
            CaseDraft,
            spec_hash=f"e2e-case-draft-{case.id}-{case_content_hash(case)}",
            operation_id="e2e_case_draft_generation",
            task_type="e2e_case_draft_generation",
            use_cache=False,
        )
        return draft, False
    except Exception:  # noqa: BLE001（无 key/网络/非法输出 → 规则降级）
        return None, True


def _assertion_evidence_ok(steps: list[dict], case: TestCase, requirement: Requirement | None) -> bool:
    corpus = " ".join(
        [
            case.expected_result or "",
            " ".join(case.steps or []),
            requirement.description if requirement else "",
            requirement.title if requirement else "",
        ]
    ).lower()
    for step in steps:
        if step.get("action") == "assert_text":
            expected = _text(step.get("expected"))
            if expected and _norm(expected) in _norm(corpus):
                return True
    return False


def _build_verification(steps: list[dict], cleanup: list[dict], requires_write: bool, navigation_unverified: bool, has_navigation: bool = False) -> dict:
    target_actions = [s for s in steps if s.get("action") in TARGET_REQUIRED_ACTIONS]
    has_assertion = scenario_has_assertion(steps)
    verification = {
        "locator": {
            "state": "unverified" if target_actions else "not_applicable",
            "ack_required": bool(target_actions),
            "policy": "ai_generated" if target_actions else "none",
        },
        "assertion": {
            "state": "unverified" if has_assertion else "incomplete",
            "ack_required": has_assertion,
            "policy": "ai_generated" if has_assertion else "missing",
        },
        "cleanup": {
            "state": ("not_applicable" if not requires_write else ("unverified" if cleanup else "incomplete")),
            "ack_required": bool(requires_write and cleanup),
            "policy": "ai_generated" if cleanup else ("missing" if requires_write else "none"),
        },
        "navigation": {
            "state": ("not_applicable" if not has_navigation else ("unverified" if navigation_unverified else "unverified")),
            "ack_required": bool(has_navigation and navigation_unverified),
            "policy": "absolute_no_env" if navigation_unverified else ("relative_or_allowed" if has_navigation else "none"),
        },
    }
    for item in verification.values():
        item["updated_at"] = _now_iso()
    return verification


def _cleanup_effective(cleanup: list[dict]) -> bool:
    if not cleanup:
        return False
    return compute_requires_write(cleanup)


def _meta_size_ok(meta: dict) -> bool:
    try:
        return len(fingerprint.canonical(meta).encode("utf-8")) <= MAX_META_BYTES
    except Exception:  # noqa: BLE001
        return False


def _trim_meta(meta: dict) -> dict:
    meta["uncertainties"] = [str(x)[:500] for x in (meta.get("uncertainties") or [])[:10]]
    meta["risk_notes"] = [str(x)[:300] for x in (meta.get("risk_notes") or [])[:10]]
    meta["step_sources"] = (meta.get("step_sources") or [])[:40]
    if not _meta_size_ok(meta):
        meta["step_sources"] = meta["step_sources"][:10]
        meta["uncertainties"] = meta["uncertainties"][:3]
        meta["risk_notes"] = meta["risk_notes"][:3]
        meta["meta_truncated"] = True
    return meta


def _source_public(source_type: str, snapshot: dict, case: TestCase) -> dict:
    return {
        "source_type": source_type,
        "requirement_id": snapshot.get("requirement_id"),
        "test_point_id": snapshot.get("test_point_id"),
        "test_case_id": case.id,
        "test_case_title": case.name,
        "test_case_version": case.version,
        "test_case_hash": case_content_hash(case),
        "test_case_status": case.status,
        "test_case_type": case.case_type,
        "source_snapshot": snapshot,
    }


def generate_case_draft(db: Session, case: TestCase, environment: E2EEnvironment | None = None) -> dict:
    """生成 preview/导入共用的草稿数据；不落库。"""
    point, requirement = _source_context(db, case)
    rules = (
        db.query(BusinessRule)
        .filter(BusinessRule.requirement_id == requirement.id, BusinessRule.stale.is_(False))
        .limit(10)
        .all()
        if requirement is not None
        else []
    )
    snapshot = _source_snapshot(db, case, point, requirement)
    draft, degraded = _llm_steps(case, point, requirement, rules)
    if draft is None:
        degraded = True
        rule_steps, uncertainties, risks = _rule_steps(case)
        draft = CaseDraft(
            name=f"{case.module_name or '未分模块'}｜{case.name[:160]}",
            module=case.module_name or "",
            description=(case.expected_result or case.name)[:500],
            priority=case.level if case.level in {"P0", "P1", "P2", "P3"} else "P1",
            uncertainties=uncertainties,
            risk_notes=risks,
            steps=[CaseDraftStep(**step) for step in rule_steps],
            cleanup_steps=[],
        )
        step_sources = [
            {"phase": "main", "index": idx, "step_hash": _step_hash(step), "origin": "case_step", "case_step_index": idx + 1, "source_text": (case.steps or [""])[idx][:200] if idx < len(case.steps or []) else "", "confidence": None}
            for idx, step in enumerate(rule_steps)
        ]
    else:
        step_sources = [
            {"phase": "main", "index": idx, "step_hash": _step_hash(step.model_dump(exclude_none=True)), "origin": "llm", "case_step_index": None, "source_text": "", "confidence": None}
            for idx, step in enumerate(draft.steps[:MAX_STEPS])
        ]

    steps, notes = _valid_step_dicts(draft.steps, phase="主步骤")
    cleanup, cleanup_notes = _valid_step_dicts(draft.cleanup_steps, phase="清理步骤")
    if not degraded and not any(step.get("action", "").startswith("assert_") for step in steps):
        rule_steps, _, _ = _rule_steps(case)
        fallback_asserts = [step for step in rule_steps if step.get("action", "").startswith("assert_")]
        if fallback_asserts:
            steps.extend(fallback_asserts)
            notes.append("模型未给出断言，已从用例预期步骤补充可观察断言（需人工确认）")
    uncertainties = list(draft.uncertainties or []) + notes + cleanup_notes
    risk_notes = list(draft.risk_notes or [])
    try:
        steps, nav_policies, navigation_unverified = _apply_url_policy(steps, environment)
        cleanup, cleanup_policies, cleanup_unverified = _apply_url_policy(cleanup, environment)
        navigation_unverified = navigation_unverified or cleanup_unverified
    except DraftError:
        raise
    if not steps:
        steps = [{"action": "navigate", "url": "/"}]
        uncertainties.append("模型输出没有合法步骤，已降级为导航占位")
        degraded = True
    requires_write = compute_requires_write(steps) or compute_requires_write(cleanup)
    step_sources = []
    for index, step in enumerate(steps):
        step_sources.append({
            "phase": "main",
            "index": index,
            "step_hash": _step_hash(step),
            "origin": "case_step" if degraded else "llm",
            "case_step_index": (index + 1) if degraded else None,
            "source_text": ((case.steps or [""])[index][:200] if degraded and index < len(case.steps or []) else ""),
            "confidence": None,
        })
    for index, step in enumerate(cleanup):
        step_sources.append({
            "phase": "cleanup",
            "index": index,
            "step_hash": _step_hash(step),
            "origin": "ai",
            "case_step_index": None,
            "source_text": "",
            "confidence": None,
        })
    verification = _build_verification(
        steps,
        cleanup,
        requires_write,
        navigation_unverified,
        has_navigation=any(s.get("action") in ("navigate", "assert_url") for s in steps),
    )
    if not scenario_has_assertion(steps):
        verification["assertion"]["state"] = "incomplete"
        risk_notes.append("用例未给出可观察断言：请人工补充断言后再审核")
    if requires_write and not cleanup:
        verification["cleanup"]["state"] = "incomplete"
        risk_notes.append("写操作没有清理方案：请人工补充真实清理步骤")
    if requires_write and cleanup and not _cleanup_effective(cleanup):
        verification["cleanup"]["state"] = "incomplete"
        risk_notes.append("清理步骤只有导航/等待/断言，不能视为有效清理")
    assertion_unverified = scenario_has_assertion(steps) and not _assertion_evidence_ok(steps, case, requirement)
    if assertion_unverified:
        risk_notes.append("断言文本未在来源用例/需求中找到依据，需要人工确认")
    if (requirement is not None and _status_of(requirement) in UPSTREAM_WARN_STATUSES) or (
        point is not None and _status_of(point) in UPSTREAM_WARN_STATUSES
    ):
        risk_notes.append("来源需求/测试点未审核：生成仅作兼容，审核前必须人工确认来源链")
    if navigation_unverified:
        risk_notes.append("导航为无环境的绝对 URL，尚未经过环境允许域名校验")
    if degraded:
        risk_notes.append("LLM 不可用或输出非法，本次使用规则降级")

    meta = {
        "meta_version": 2,
        "generator": "rule" if degraded else "llm",
        "degraded": bool(degraded),
        "generated_at": _now_iso(),
        "prompt_version": get_prompt_version() or "",
        "source_snapshot": snapshot,
        "verification": verification,
        "cleanup_origin": "ai" if cleanup else "none",
        "mapping_status": "exact" if not degraded else "partial",
        "assertion_unverified": bool(assertion_unverified),
        "meta_truncated": False,
        "uncertainties": uncertainties[:10],
        "risk_notes": risk_notes[:10],
        "step_sources": step_sources[:40],
        "navigation_policies": nav_policies[:20],
    }
    meta = _trim_meta(meta)
    code = f"AI-C{case.id}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    return {
        "test_case_id": case.id,
        "project_id": _effective_project(db, case),
        "source": _source_public("testcase_ai", snapshot, case),
        "code": code,
        "name": (draft.name or case.name)[:200],
        "module": (draft.module or case.module_name or "")[:128],
        "description": (draft.description or case.expected_result or case.name)[:2000],
        "priority": draft.priority or "P1",
        "preconditions": case.preconditions or [],
        "steps": steps,
        "cleanup_steps": cleanup,
        "requires_write": bool(requires_write),
        "verification": verification,
        "assertion_unverified": bool(assertion_unverified),
        "navigation_unverified": bool(navigation_unverified),
        "uncertainties": meta["uncertainties"],
        "risk_notes": meta["risk_notes"],
        "step_sources": meta["step_sources"],
        "source_meta": meta,
        "degraded": bool(degraded),
        "legacy_ai_unverified": False,
    }


# ---------------------------------------------------------------- 校验/落库


def validate_case_for_conversion(db: Session, case: TestCase) -> None:
    if case is None or case.deleted_at is not None:
        raise DraftError("TESTCASE_NOT_FOUND", "功能用例不存在或已删除")
    if case.case_type != "functional":
        raise DraftError("TESTCASE_NOT_FUNCTIONAL", "只支持功能用例转换（case_type=functional）")
    if case.status != "approved":
        raise DraftError("TESTCASE_NOT_APPROVED", "功能用例未审核通过，不能生成浏览器场景草稿")
    if semantic_approval_blocked(db, case):
        raise DraftError("SOURCE_INVALID", "功能用例的规则或原文依据需重新核对")
    if getattr(case, "stale", False):
        raise DraftError("TESTCASE_STALE", "功能用例已失效，请先复核或重新生成")
    point, requirement = _source_context(db, case)
    if point is None or point.deleted_at is not None:
        raise DraftError("SOURCE_INVALID", "来源测试点不存在或已删除")
    if _status_of(point) in UPSTREAM_HARD_STATUSES:
        raise DraftError("SOURCE_INVALID", "来源测试点已失效/驳回/删除")
    if requirement is not None and _status_of(requirement) in UPSTREAM_HARD_STATUSES:
        raise DraftError("SOURCE_INVALID", "来源需求已失效/驳回/删除")
    if _effective_project(db, case) is None:
        raise DraftError("PROJECT_REQUIRED", "无法推导项目归属：请先为用例/测试点/需求设置项目")


def _unique_code(db: Session, project_id: int | None, base: str) -> str:
    code = base[:64]
    if db.query(E2EScenario).filter(E2EScenario.code == code, E2EScenario.deleted_at.is_(None), E2EScenario.project_id == project_id).first() is None:
        return code
    for index in range(2, 50):
        candidate = f"{base[:60]}-{index}"
        if db.query(E2EScenario).filter(E2EScenario.code == candidate, E2EScenario.deleted_at.is_(None), E2EScenario.project_id == project_id).first() is None:
            return candidate
    raise DraftError("CODE_CONFLICT", "场景编号冲突，请稍后重试")


def _active_source_scenario(db: Session, case_id: int) -> E2EScenario | None:
    return (
        db.query(E2EScenario)
        .filter(
            E2EScenario.source_type == "testcase_ai",
            E2EScenario.source_test_case_id == case_id,
            E2EScenario.deleted_at.is_(None),
        )
        .order_by(E2EScenario.id.asc())
        .first()
    )


def persist_case_draft(db: Session, case: TestCase, draft: dict, environment: E2EEnvironment | None = None) -> E2EScenario:
    existing = _active_source_scenario(db, case.id)
    if existing is not None:
        raise DraftError("ALREADY_GENERATED", f"该用例已有活跃场景 #{existing.id}")
    code = _unique_code(db, draft["project_id"], draft["code"])
    scenario = E2EScenario(
        project_id=draft["project_id"],
        module=draft["module"],
        name=draft["name"],
        code=code,
        description=draft["description"],
        priority=draft["priority"],
        preconditions=draft["preconditions"],
        steps=draft["steps"],
        cleanup_steps=draft["cleanup_steps"],
        source="ai",
        source_type="testcase_ai",
        source_test_case_id=case.id,
        source_test_point_id=draft["source"]["test_point_id"],
        source_case_version=case.version,
        source_case_hash=draft["source"]["test_case_hash"],
        source_meta=draft["source_meta"],
        requires_write=draft["requires_write"],
        enabled=True,
        requirement_id=draft["source"]["requirement_id"],
        schema_version="1.0",
    )
    db.add(scenario)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = _active_source_scenario(db, case.id)
        if existing is not None:
            raise DraftError("ALREADY_GENERATED", f"该用例已有活跃场景 #{existing.id}")
        raise
    db.add(E2EScenarioVersion(scenario_id=scenario.id, version=1, snapshot=web_scenario(scenario), change_source="ai"))
    db.commit()
    audit_record(
        db,
        target_type="e2e_scenario",
        target_id=scenario.id,
        action="create",
        after={"source_test_case_id": case.id, "source_case_version": case.version, "generated": True},
        reviewer="ai",
        reason=f"生成自功能用例 #{case.id}（源版本 v{case.version}）",
    )
    db.commit()
    return scenario


def update_step_sources_on_edit(scenario: E2EScenario) -> None:
    """人工编辑后按 step_hash 重算来源映射；不按旧 index 硬套。"""
    meta = dict(scenario.source_meta or {})
    old_sources = list(meta.get("step_sources") or [])
    used: set[int] = set()
    new_sources: list[dict] = []
    for phase, steps in (("main", scenario.steps or []), ("cleanup", scenario.cleanup_steps or [])):
        for index, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            step_hash = _step_hash(step)
            match = None
            for pos, item in enumerate(old_sources):
                if pos in used or not isinstance(item, dict):
                    continue
                if item.get("phase") == phase and item.get("step_hash") == step_hash:
                    match = (pos, item)
                    break
            if match is not None:
                used.add(match[0])
                new_sources.append({**match[1], "index": index, "phase": phase})
            else:
                new_sources.append({"phase": phase, "index": index, "step_hash": step_hash, "origin": "manual", "case_step_index": None, "source_text": "", "confidence": None})
    meta["step_sources"] = new_sources[:40]
    meta["mapping_status"] = "exact" if len(new_sources) == len([s for s in (scenario.steps or []) + (scenario.cleanup_steps or []) if isinstance(s, dict)]) and all(s.get("origin") != "manual" for s in new_sources) else "partial"
    if scenario.cleanup_steps:
        original_cleanup = [s for s in old_sources if s.get("phase") == "cleanup"]
        if original_cleanup:
            meta["cleanup_origin"] = "human"
    scenario.source_meta = meta


# ---------------------------------------------------------------- approve 门禁


def _verification_defaults(scenario: E2EScenario) -> dict:
    steps = scenario.steps or []
    cleanup = scenario.cleanup_steps or []
    write = bool(scenario.requires_write)
    target = any(isinstance(s, dict) and s.get("action") in TARGET_REQUIRED_ACTIONS for s in steps)
    nav = any(isinstance(s, dict) and s.get("action") in ("navigate", "assert_url") for s in steps)
    return {
        "locator": {"state": "unverified" if target else "not_applicable", "ack_required": bool(target), "policy": "ai_generated" if target else "none"},
        "assertion": {"state": "unverified" if scenario_has_assertion(steps) else "incomplete", "ack_required": scenario_has_assertion(steps), "policy": "ai_generated" if scenario_has_assertion(steps) else "missing"},
        "cleanup": {"state": "not_applicable" if not write else ("unverified" if cleanup else "incomplete"), "ack_required": bool(write and cleanup), "policy": "ai_generated" if cleanup else ("missing" if write else "none")},
        "navigation": {"state": "not_applicable" if not nav else "unverified", "ack_required": False, "policy": "relative_or_allowed" if nav else "none"},
    }


def verification_map(scenario: E2EScenario) -> dict:
    meta = scenario.source_meta or {}
    current = meta.get("verification") or {}
    defaults = _verification_defaults(scenario)
    result = {}
    for dim in DIMENSIONS:
        value = dict(defaults.get(dim) or {})
        value.update(current.get(dim) or {})
        result[dim] = value
    return result


def _legacy_suspect_assertion(scenario: E2EScenario) -> bool:
    asserts = [s for s in (scenario.steps or []) if isinstance(s, dict) and s.get("action") == "assert_text"]
    if len(asserts) != 1:
        return False
    step = asserts[0]
    target = step.get("target") if isinstance(step.get("target"), dict) else {}
    name = _text(target.get("name"))
    expected = _text(step.get("expected"))
    module = _text(scenario.module)
    if name and expected and name == expected and (name == module or name in GENERIC_ASSERTIONS):
        return True
    return False


def _legacy_suspect_cleanup(scenario: E2EScenario) -> bool:
    cleanup = scenario.cleanup_steps or []
    if len(cleanup) != 3:
        return False
    actions = [s.get("action") if isinstance(s, dict) else "" for s in cleanup]
    if actions != ["navigate", "click", "assert_text"]:
        return False
    first = cleanup[0] or {}
    second = cleanup[1] or {}
    third = cleanup[2] or {}
    target = second.get("target") if isinstance(second.get("target"), dict) else {}
    third_target = third.get("target") if isinstance(third.get("target"), dict) else {}
    return (
        _text(first.get("url")) == "/list"
        and _text(target.get("name")) == "删除"
        and _text(third.get("expected")) == "删除成功"
    )


def _initial_version_same(scenario: E2EScenario, db: Session, key: str) -> bool:
    version = (
        db.query(E2EScenarioVersion)
        .filter(E2EScenarioVersion.scenario_id == scenario.id)
        .order_by(E2EScenarioVersion.version.asc())
        .first()
    )
    if version is None:
        return False
    snapshot = version.snapshot or {}
    old_steps = snapshot.get("steps") if key == "assertion" else snapshot.get("cleanup_steps")
    new_steps = scenario.steps if key == "assertion" else scenario.cleanup_steps
    if not isinstance(old_steps, list) or not isinstance(new_steps, list):
        return False
    return fingerprint.canonical(old_steps) == fingerprint.canonical(new_steps)


def _case_for_scenario(db: Session, scenario: E2EScenario) -> TestCase | None:
    return db.get(TestCase, scenario.source_test_case_id) if scenario.source_test_case_id else None


def approve_gate(db: Session, scenario: E2EScenario, acks: dict[str, bool] | None, reason: str) -> dict:
    """返回 {errors, reconfirm, snapshot, verification, legacy}；不改库。"""
    errors: list[dict] = []
    acks = acks or {}
    legacy = legacy_ai_unverified(scenario)
    verification = verification_map(scenario)
    meta = dict(scenario.source_meta or {})
    case = _case_for_scenario(db, scenario)
    snapshot = dict(meta.get("source_snapshot") or {})

    if not is_ai_scenario(scenario):
        return {"errors": [], "reconfirm": False, "snapshot": snapshot, "verification": verification, "legacy": False}

    # 旧 AI 场景：必须显式确认
    if legacy and not acks.get("legacy_unverified"):
        errors.append({"code": "LEGACY_AI_ACK_REQUIRED", "message": "旧 AI 场景需要显式确认「已人工复核」"})
    if legacy and _legacy_suspect_assertion(scenario) and _initial_version_same(scenario, db, "assertion"):
        errors.append({"code": "LEGACY_AI_EDIT_REQUIRED", "message": "疑似占位断言且自创建以来未修改：请先人工修改断言"})
    if legacy and _legacy_suspect_cleanup(scenario) and _initial_version_same(scenario, db, "cleanup"):
        errors.append({"code": "LEGACY_AI_EDIT_REQUIRED", "message": "疑似模板清理且自创建以来未修改：请先人工修改清理步骤"})

    # 来源用例
    if scenario.source_test_case_id is not None:
        if case is None or case.deleted_at is not None:
            errors.append({"code": "SOURCE_DELETED", "message": "来源功能用例已删除，不能审核。"})
            return {"errors": errors, "reconfirm": False, "snapshot": snapshot, "verification": verification, "legacy": legacy}
        if case.status != "approved":
            errors.append({"code": "SOURCE_NOT_APPROVED", "message": "来源功能用例已不是已通过状态，请先重新审核用例"})
        if case.case_type != "functional":
            errors.append({"code": "SOURCE_INVALID", "message": "来源用例不是功能用例"})
        if semantic_approval_blocked(db, case):
            errors.append({"code": "SOURCE_INVALID", "message": "来源功能用例的规则或原文依据需重新核对"})
        expected_hash = case_content_hash(case)
        outdated = (scenario.source_case_version != case.version) or (scenario.source_case_hash != expected_hash)
        if outdated:
            errors.append({"code": "SOURCE_OUTDATED", "message": f"来源用例已更新（生成时 v{scenario.source_case_version} → 当前 v{case.version}），请重新生成或人工确认来源版本"})
        else:
            outdated = False
    else:
        outdated = False

    # 需求/测试点状态
    req = db.get(Requirement, snapshot.get("requirement_id")) if snapshot.get("requirement_id") else None
    point = db.get(TestPoint, snapshot.get("test_point_id")) if snapshot.get("test_point_id") else None
    current_req = _status_of(req)
    current_point = _status_of(point)
    hard = False
    if req is not None and current_req in UPSTREAM_HARD_STATUSES:
        errors.append({"code": "SOURCE_INVALID", "message": f"来源需求状态为 {current_req}，不能审核"})
        hard = True
    if point is not None and current_point in UPSTREAM_HARD_STATUSES:
        errors.append({"code": "SOURCE_INVALID", "message": f"来源测试点状态为 {current_point}，不能审核"})
        hard = True
    if req is None and snapshot.get("requirement_id"):
        errors.append({"code": "SOURCE_INVALID", "message": "来源需求不存在"})
        hard = True
    if point is None and snapshot.get("test_point_id"):
        errors.append({"code": "SOURCE_INVALID", "message": "来源测试点不存在"})
        hard = True
    changed = bool(source_status_changes(db, scenario))
    needs_source_ack = any(
        status in UPSTREAM_WARN_STATUSES for status in (current_req, current_point)
    ) or changed
    if needs_source_ack and not acks.get("source_chain"):
        errors.append({"code": "SOURCE_CHAIN_ACK_REQUIRED", "message": "来源链未审核或已变化，需要显式确认来源链"})
    if outdated and not acks.get("source_version"):
        errors.append({"code": "SOURCE_OUTDATED", "message": "来源用例版本已变化，需要显式确认来源版本"})

    # 验证维度
    for dim, field in (("locator", "locators"), ("assertion", "assertions"), ("cleanup", "cleanup"), ("navigation", "navigation")):
        info = verification.get(dim) or {}
        state = info.get("state")
        if state == "incomplete":
            errors.append({"code": f"{dim.upper()}_INCOMPLETE", "message": f"{dim} 缺失必要信息，不能审核"})
        elif state == "unverified" and info.get("ack_required") and not acks.get(field):
            errors.append({"code": f"{dim.upper()}_ACK_REQUIRED", "message": f"{dim} 尚未验证，需要人工确认"})

    # 清理有效动作
    if scenario.requires_write and scenario.cleanup_steps and not _cleanup_effective(scenario.cleanup_steps):
        errors.append({"code": "CLEANUP_NOT_EFFECTIVE", "message": "清理步骤只有导航/等待/断言，不能视为有效清理"})

    if any(acks.values()) and not _text(reason):
        errors.append({"code": "REASON_REQUIRED", "message": "人工确认/覆盖必须填写原因"})

    return {"errors": errors, "reconfirm": bool(outdated or changed), "snapshot": snapshot, "verification": verification, "legacy": legacy}


def apply_approve_meta(db: Session, scenario: E2EScenario) -> None:
    was_legacy = legacy_ai_unverified(scenario)
    if (scenario.source == "ai" or was_legacy) and not scenario.source_type:
        scenario.source_type = "requirement_ai" if scenario.requirement_id else "ai_unknown"
    meta = dict(scenario.source_meta or {})
    case = _case_for_scenario(db, scenario)
    point, requirement = _source_context(db, case) if case is not None else (None, None)
    snapshot = dict(meta.get("source_snapshot") or {})
    if case is not None:
        snapshot.update(
            {
                "requirement_id": requirement.id if requirement is not None else snapshot.get("requirement_id"),
                "test_point_id": point.id if point is not None else snapshot.get("test_point_id"),
                "test_case_id": case.id,
                "requirement_status": _status_of(requirement),
                "test_point_status": _status_of(point),
                "test_case_status": _status_of(case, "status"),
                "captured_at": _now_iso(),
            }
        )
    verification = verification_map(scenario)
    for dim, info in verification.items():
        if info.get("state") not in ("incomplete", "not_applicable"):
            info["state"] = "acknowledged"
            info["acknowledged_at"] = _now_iso()
    meta["source_snapshot"] = snapshot
    meta["verification"] = verification
    scenario.source_meta = meta


# ---------------------------------------------------------------- 执行快照/防御


def source_snapshot_for_run(db: Session, scenario: E2EScenario) -> dict:
    snapshot = dict((scenario.source_meta or {}).get("source_snapshot") or {})
    case = _case_for_scenario(db, scenario)
    point = db.get(TestPoint, scenario.source_test_point_id) if scenario.source_test_point_id else None
    requirement = db.get(Requirement, scenario.requirement_id) if scenario.requirement_id else None
    return {
        "type": _source_type_for(scenario),
        "requirement": {"id": requirement.id, "title": requirement.title} if requirement is not None else None,
        "test_point": {"id": point.id, "title": point.title} if point is not None else None,
        "test_case": {
            "id": case.id,
            "title": case.name,
            "version": scenario.source_case_version,
            "content_hash": scenario.source_case_hash,
        }
        if case is not None
        else None,
        "captured_at": snapshot.get("captured_at") or _now_iso(),
    }


def execution_source_errors(db: Session, scenario: E2EScenario) -> list[str]:
    if not is_ai_scenario(scenario):
        return []
    errors: list[str] = []
    meta = scenario.source_meta or {}
    verification = verification_map(scenario)
    for dim, info in verification.items():
        if info.get("state") == "incomplete":
            errors.append(f"{dim} 信息不完整，不能执行")
    if scenario.source_test_case_id is not None:
        case = _case_for_scenario(db, scenario)
        if case is None or case.deleted_at is not None:
            errors.append("来源功能用例已删除")
            return errors
        if case.status != "approved" or case.case_type != "functional":
            errors.append("来源功能用例不是已通过的功能用例")
        if semantic_approval_blocked(db, case):
            errors.append("来源功能用例的规则或原文依据需重新核对")
        if scenario.source_meta and source_status_changes(db, scenario):
            errors.append("来源链状态已变化，请重新审核场景")
    snapshot = meta.get("source_snapshot") or {}
    req = db.get(Requirement, snapshot.get("requirement_id")) if snapshot.get("requirement_id") else None
    point = db.get(TestPoint, snapshot.get("test_point_id")) if snapshot.get("test_point_id") else None
    for label, obj in (("需求", req), ("测试点", point)):
        if obj is None:
            continue
        status = _status_of(obj)
        if status in UPSTREAM_HARD_STATUSES:
            errors.append(f"来源{label}状态为 {status}")
    return errors


# ---------------------------------------------------------------- 后台批量导入


def _job_stats() -> dict:
    return {"total": 0, "created": 0, "skipped": 0, "failed": 0, "created_items": [], "skipped_items": [], "failed_items": []}


def _execute_case_draft(db: Session, job_id: int, items: list[dict]) -> None:
    from app.core import jobs as job_governance

    job = db.get(AiJob, job_id)
    stats = _job_stats()
    stats["total"] = len(items)
    try:
        if job is None:
            return
        preflight_errors = []
        for item in items:
            if job_governance.is_cancelled(db, job_id):
                raise job_governance.JobCancelled(f"job {job_id} cancelled")
            case = db.get(TestCase, int(item.get("test_case_id") or 0))
            try:
                validate_case_for_conversion(db, case)
                if case.version != int(item.get("expected_version") or 0) or case_content_hash(case) != item.get("expected_content_hash"):
                    raise DraftError("SOURCE_CHANGED", "来源用例版本/内容已变化，请重新预览")
            except DraftError as error:
                preflight_errors.append({"test_case_id": item.get("test_case_id"), "reason": error.code, "message": error.message})
        if preflight_errors:
            stats["failed"] = len(preflight_errors)
            stats["failed_items"] = preflight_errors
            job.status = "failed"
            job.error = "来源用例已变化，请重新预览后再导入"
            job.result = stats
            job.finished_at = datetime.utcnow()
            db.commit()
            return

        for index, item in enumerate(items, start=1):
            if job_governance.is_cancelled(db, job_id):
                raise job_governance.JobCancelled(f"job {job_id} cancelled")
            case_id = int(item.get("test_case_id") or 0)
            case = db.get(TestCase, case_id)
            existing = _active_source_scenario(db, case_id)
            if existing is not None:
                stats["skipped"] += 1
                stats["skipped_items"].append({"test_case_id": case_id, "reason": "already_generated", "scenario_id": existing.id})
            else:
                try:
                    draft = generate_case_draft(db, case)
                    scenario = persist_case_draft(db, case, draft)
                    stats["created"] += 1
                    stats["created_items"].append({"test_case_id": case_id, "scenario_id": scenario.id, "code": scenario.code, "name": scenario.name, "degraded": bool(draft.get("degraded"))})
                except DraftError as error:
                    if error.code == "ALREADY_GENERATED":
                        existing = _active_source_scenario(db, case_id)
                        stats["skipped"] += 1
                        stats["skipped_items"].append({"test_case_id": case_id, "reason": "already_generated", "scenario_id": existing.id if existing else None})
                    else:
                        stats["failed"] += 1
                        stats["failed_items"].append({"test_case_id": case_id, "reason": error.code, "message": error.message})
                except Exception as error:  # noqa: BLE001
                    db.rollback()
                    stats["failed"] += 1
                    stats["failed_items"].append({"test_case_id": case_id, "reason": "generation_failed", "message": str(error)[:300]})
            job.progress = max(0, min(99, int(index * 99 / max(1, len(items)))))
            job.heartbeat_at = datetime.utcnow()
            job.result = dict(stats)
            db.commit()

        if stats["failed"] and stats["created"]:
            job.status = "partial_succeeded"
        elif stats["failed"]:
            job.status = "failed"
        else:
            job.status = "succeeded"
        job.progress = 100
        job.result = {**stats, "stage": "done"}
        job.finished_at = datetime.utcnow()
        db.commit()
    except job_governance.JobCancelled:
        db.rollback()
        job_governance.mark_cancelled(db, job_id)
    except Exception as error:  # noqa: BLE001
        db.rollback()
        job = db.get(AiJob, job_id)
        if job is not None:
            job.status = "failed"
            job.error = str(error)[:500]
            job.finished_at = datetime.utcnow()
            db.commit()


def run_case_draft_sync(db: Session, job_id: int, items: list[dict]) -> None:
    """wait=True 测试/脚本路径：复用请求 Session，避免后台 SessionLocal 看不到测试库。"""
    _execute_case_draft(db, job_id, items)


def run_case_draft_job(job_id: int, items: list[dict]) -> None:
    from app.core import jobs as job_governance
    from app.core.db import SessionLocal

    db = SessionLocal()
    try:
        _execute_case_draft(db, job_id, items)
    finally:
        job_governance.unregister_thread(job_id)
        db.close()
