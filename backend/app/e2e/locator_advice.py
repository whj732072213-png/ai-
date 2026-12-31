"""仅对人工点选、可还原到静态页面的定位错误提出建议。临时验证不写场景及审核状态。"""
import hmac
import re
import tempfile
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from fastapi import HTTPException

from app.core.fingerprint import build as fingerprint
from app.e2e import case_draft, probe
from app.e2e.validation import validate_scenario_steps, web_origin
from app.models import E2EEnvironment, E2ERun, E2EScenario, E2EStepResult, Project
from app.reports import candidate, worksheet

_ACTIONS = {
    "click",
    "fill",
    "select_option",
    "check",
    "uncheck",
    "hover",
    "assert_text",
    "assert_visible",
    "assert_value",
}
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{1,63}")
_WORD = re.compile(r"[\w一-鿿 ()（）·-]{2,40}")
_EXCLUDED = re.compile(
    r"(?i)(token|password|secret|user.?name|credential|bearer|cookie|api.?key|(?:order|ticket).?id|订单号|票号|密码|姓名|手机|验证码|身份证|\d{6})"
)
_ROLES = {
    "button",
    "checkbox",
    "combobox",
    "link",
    "menuitem",
    "radio",
    "tab",
    "textbox",
    "heading",
    "switch",
    "option",
}


def _now():
    return datetime.utcnow()


def _reject(note="执行来源、环境或页面已变化，请从原始失败重新核对"):
    raise HTTPException(409, note)


def _text(value, pattern=_WORD):
    if not isinstance(value, str) or not pattern.fullmatch(value) or _EXCLUDED.search(value):
        return ""
    try:
        return worksheet._Fields.safe_text(value)
    except ValueError:
        return ""


def _key(locator):
    if not isinstance(locator, dict) or not set(locator) <= {"type", "name", "value", "role", "exact"}:
        return ""
    locator = {k: v for k, v in locator.items() if v is not None and v != ""}
    kind = locator.get("type")
    if "exact" in locator and type(locator["exact"]) is not bool:
        return ""
    if kind == "css" and set(locator) <= {"type", "name", "exact"}:
        value = str(locator.get("name") or "")
        return _text(value[1:], _IDENTIFIER) if value.startswith(("#", ".")) else ""
    if kind == "test_id" and set(locator) <= {"type", "value", "exact"}:
        return _text(locator.get("value"), _IDENTIFIER)
    if kind == "role" and (not isinstance(locator.get("role"), str) or locator.get("role") not in _ROLES):
        return ""
    if (
        kind in ("role", "text", "label", "placeholder")
        and "value" not in locator
        and (kind == "role" or "role" not in locator)
    ):
        return _text(locator.get("name"))
    return ""


def _utc(stamp):
    return stamp.astimezone(timezone.utc).replace(tzinfo=None) if stamp.tzinfo else stamp


def _scope(db, info):
    if info.get("kind") != "web" or not info["active"] or not info["asset_id"]:
        _reject("只有活跃项目中可追溯的场景才能检查定位器")
    if info["code"] not in ("E2E_001", "E2E_002"):
        _reject("此错误不属于定位器缺失或多匹配，请先核对执行证据")
    if info["action"] not in _ACTIONS or info["phase"] == "teardown" or info["round"] != 0:
        _reject("清理、循环、数量或反向断言需保留原语义，请手动核对")
    pid = info["project_id"]
    project = db.get(Project, pid)
    scene = db.get(E2EScenario, info["asset_id"])
    env = db.get(E2EEnvironment, info["environment_id"]) if info.get("environment_id") else None
    if not project or project.status != "active" or not scene or scene.deleted_at or scene.project_id != pid:
        _reject("原场景或执行项目已变化，请先核对归属")
    if (
        not scene.enabled
        or scene.review_status != "approved"
        or scene.current_version != info["version"]
        or case_draft.execution_source_errors(db, scene)
    ):
        _reject("当前场景的版本、来源或审核状态已变化，请先核对最新场景")
    if not env or env.deleted_at or env.project_id != pid or not env.enabled or not env.isolated:
        _reject("仅允许在原项目启用的隔离环境核验定位器")
    run = db.get(E2ERun, info["run_id"])
    row = db.get(E2EStepResult, info["result_id"])
    if (
        not run
        or not row
        or row.run_id != run.id
        or run.project_id != pid
        or run.environment_id != env.id
        or run.status not in ("failed", "error", "cancelled", "interrupted")
        or row.scenario_id != scene.id
        or row.scenario_version != scene.current_version
        or row.status not in ("failed", "error")
        or row.action != info["action"]
        or row.error_code != info["code"]
    ):
        _reject()
    if not run.started_at or not env.updated_at or _utc(env.updated_at) > _utc(run.started_at):
        _reject("无法确认执行时的环境，或环境在执行后已变更。请人工核对原始记录")
    snapshots = [
        s
        for s in (run.scenario_snapshot or [])
        if isinstance(s, dict)
        and s.get("scenario_id") == scene.id
        and s.get("phase", "main") == info["phase"]
    ]
    index = info["step"] - 1
    if (
        not snapshots
        or any(
            s.get("version") != scene.current_version
            or s.get("steps") != scene.steps
            or (s.get("cleanup_steps") or []) != (scene.cleanup_steps or [])
            for s in snapshots
        )
        or not 0 <= index < len(scene.steps)
        or row.step_index != index
        or row.phase != info["phase"]
        or row.round
    ):
        _reject("执行快照、版本或步骤与当前场景不符，请手动核查")
    step = scene.steps[index]
    target = step.get("target")
    if (
        step.get("action") != row.action
        or step.get("match", "unique") != "unique"
        or step.get("scope")
        or step.get("when")
        or step.get("index") is not None
        or not _key(target)
        or (row.target_snapshot and row.target_snapshot != target)
    ):
        _reject("该步骤使用范围、顺序、动态值或复杂定位器，请在场景中人工核对")
    url = None
    for previous in scene.steps[:index]:
        if previous.get("action") == "navigate":
            url = previous.get("url") if not previous.get("when") else None
        elif previous.get("action") not in (
            "assert_text",
            "assert_visible",
            "assert_count",
            "assert_url",
            "wait_for",
        ):
            url = None
    if (
        not isinstance(url, str)
        or not url
        or url.startswith("//")
        or url != url.strip()
        or any(t in url for t in ("$", "{", "}", "?", "#", "\\", "@"))
    ):
        _reject("无法直接还原失败前的静态页面。请在原会话里核对登录、操作和页面状态")
    try:
        # 和 Runner 的 new URL(step.url, baseUrl) 一样，前导斜杠从站点根目录开始。
        resolved = probe._target_url(scene, env, urljoin(env.base_url, url))
        parsed = urlsplit(resolved)
        if (
            web_origin(resolved) != web_origin(env.base_url)
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
            or _EXCLUDED.search(parsed.path)
        ):
            _reject("仅支持原环境内不含参数的静态页面")
    except (ValueError, probe.ProbeError):
        _reject("核对场景和环境中的页面地址后再尝试")
    ref = {k: info[k] for k in ("kind", "run_id", "result_id", "project_id")}
    source = candidate._seal(
        {
            "kind": "locator-source",
            "ref": ref,
            "asset": scene.id,
            "version": scene.current_version,
            "stamp": fingerprint(
                {
                    "asset": scene.updated_at,
                    "env": env.updated_at,
                    "url": resolved,
                    "env_id": env.id,
                    "origins": env.allow_origins,
                    "steps": scene.steps,
                    "cleanup": scene.cleanup_steps,
                }
            ),
        }
    )
    return scene, env, ref, index, target, resolved, source


def availability(db, info):
    try:
        _, env, _, _, target, _, source = _scope(db, info)
        return dict(available=True, source=source, old=target, environment_id=env.id)
    except HTTPException as exc:
        return dict(available=False, reason=exc.detail)


def _possible(element):
    if not isinstance(element, dict) or element.get("visible") is not True or element.get("disabled"):
        return
    if element.get("type") in ("password", "hidden", "file"):
        return
    testid = _text(element.get("data_testid"), _IDENTIFIER)
    if testid:
        yield {"type": "test_id", "value": testid}
    element_id = _text(element.get("id"), _IDENTIFIER)
    if element_id:
        yield {"type": "css", "name": "#" + element_id}
    role = element.get("role") or {
        "button": "button",
        "a": "link",
        "textarea": "textbox",
        "select": "combobox",
    }.get(element.get("tag"))
    name = _text(element.get("aria_label")) or _text(element.get("text"))
    if role in _ROLES and name:
        yield {"type": "role", "role": role, "name": name, "exact": True}
    placeholder = _text(element.get("placeholder"))
    if placeholder and element.get("tag") in ("input", "textarea"):
        yield {"type": "placeholder", "name": placeholder, "exact": True}


def _choices(old, elements):
    # 相似只是线索。不能仅凭页面上只剩一个按钮就建议替换。
    items = {}
    before = _key(old).casefold()
    for el in elements[:200]:
        for target in _possible(el):
            after = _key(target).casefold()
            score = SequenceMatcher(None, before, after).ratio()
            if (
                not after
                or score < 0.70
                or old == target
                or (old.get("role") and target.get("role") and old["role"] != target["role"])
            ):
                continue
            items[fingerprint(target)] = (score, target)
    return [target for score, target in sorted(items.values(), key=lambda pair: -pair[0])[:5]]


def _signed(kind, **data):
    return dict(**data, seal=candidate._seal({"purpose": kind, "data": data}))


def _verify(kind, receipt):
    unsigned = {k: v for k, v in receipt.items() if k != "seal"}
    seal = receipt.get("seal")
    if (
        not isinstance(seal, str)
        or not re.fullmatch("[a-f0-9]{64}", seal)
        or not hmac.compare_digest(seal, candidate._seal({"purpose": kind, "data": unsigned}))
    ):
        _reject("核验凭据不匹配，请回到原失败重新检查")
    at = datetime.fromisoformat(unsigned["at"])
    if not timedelta(0) <= _now() - at < timedelta(minutes=15):
        _reject("定位建议已过期，请重新核对页面")
    return unsigned


def _probe(scene, env, url, index, targets):
    checks = [
        dict(phase="main", index=index, action=scene.steps[index]["action"], target=t, match="unique")
        for t in targets
    ]
    try:
        with tempfile.TemporaryDirectory(prefix="atp-locator-") as folder:
            result = probe.run_probe(scene, env, url, locators=checks, work_dir=Path(folder))
    except (probe.ProbeError, OSError):
        raise HTTPException(502, "页面探测未完成，请检查隔离环境、浏览器与站点状态") from None
    page = result.get("page") or {}
    rows = result.get("checks") or []
    if result.get("status") not in ("PASSED", "FAILED") or page.get("url") != url:
        _reject("页面不可达或发生跳转，请先人工核对页面与登录状态")
    if len(rows) != len(checks) or any(
        row.get("locator") != t
        or row.get("index") != index
        or row.get("action") != scene.steps[index]["action"]
        or row.get("phase") != "main"
        for row, t in zip(rows, targets)
    ):
        _reject("返回的定位器验证记录不完整")
    return rows, _choices(targets[0], page.get("elements") or [])


def suggest(db, info, source, choice):
    scene, env, ref, index, old, url, current = _scope(db, info)
    if current != source:
        _reject()
    targets = [old]
    if choice is not None:
        receipt = _verify("suggest", choice)
        if receipt["source"] != current:
            _reject()
        targets.append(receipt["target"])
    rows, options = _probe(scene, env, url, index, targets)
    # 页面读取期间若版本、环境或审核发生变化，不得签发带入凭据。
    db.expire_all()
    if _scope(db, info)[-1] != current:
        _reject()
    first = rows[0]
    status = "multiple" if info["code"] == "E2E_002" else "not_found"
    count = first.get("match_count")
    if (
        first.get("status") != status
        or first.get("error")
        or type(count) is not int
        or (count < 2 if status == "multiple" else count != 0)
    ):
        _reject("原定位错误未复现，请核对页面加载、登录状态和前置操作，无需盲目替换")
    at = _now().isoformat()
    if choice is None:
        return dict(
            result_id=ref["result_id"],
            count=count,
            choices=[_signed("suggest", source=current, target=target, at=at) for target in options],
        )
    target = targets[1]
    if (
        target not in options
        or rows[1].get("status") != "verified"
        or rows[1].get("match_count") != 1
        or rows[1].get("visible") is not True
        or rows[1].get("error")
    ):
        _reject("候选已变化、不可见或匹配不唯一，请重新检查")
    proposed = [{**step, "target": target} if i == index else step for i, step in enumerate(scene.steps)]
    if validate_scenario_steps(proposed):
        _reject("替换后的场景结构不满足当前规则，请到场景中手动核对")
    return {
        "preview": _signed(
            "preview",
            source=current,
            ref=ref,
            at=at,
            old=old,
            target=target,
            step_index=index,
            scenario_id=scene.id,
            version=scene.current_version,
            action=info["action"],
            environment_id=env.id,
        )
    }


def verify_preview(receipt):
    return _verify("preview", receipt)


def preview(db, info, ticket):
    if _scope(db, info)[-1] != ticket["source"]:
        _reject()
    return {k: v for k, v in ticket.items() if k != "source"}
