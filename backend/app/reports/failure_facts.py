"""用结构化的失败记录定位观察点。无网络调用，不读取请求、响应正文、错误原文和定位器值。"""
import re

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from app.e2e.validation import ACTIONS
from app.models import E2ERun, E2EStepResult, Execution, ExecutionResult, Project
from app.runner.assertion_diagnostics import KEY
from app.runner.snapshot_fields import integer_field

WEB = {
    "E2E_001": ("定位器未找到目标", "对照页面是否进入预期状态，再核对定位器、容器和可见性。"),
    "E2E_002": ("定位器匹配多个目标", "先核对行或弹窗范围，再验证唯一的控件。不要直接选第一个。"),
    "E2E_003": ("元素不可见", "核对当前页面、弹层遮挡与控件的显示条件。"),
    "E2E_004": ("元素暂不可操作", "核对禁用状态、遮挡、加载过程及上一步的实际影响。"),
    "E2E_005": ("等待操作超时", "核对页面是否就绪和操作触发条件，先查等待的业务状态。"),
    "E2E_006": ("页面断言未通过", "对照原始预期、实际差异和失败截图，核对前置数据。保留原断言。"),
    "E2E_007": ("页面导航失败", "核对执行环境、页面入口和跳转链，确认目标站点可用。"),
    "E2E_008": ("网络请求未完成", "检查本次环境的网络状态、允许的地址和服务可用性。"),
    "E2E_010": ("浏览器或执行进程异常", "检查浏览器运行环境和进程记录，确认是否产生残留数据。"),
    "E2E_011": ("执行环境未就绪", "核对网站入口、浏览器和环境配置。"),
    "E2E_013": ("任务超时", "定位最后完成的步骤。核对耗时和清理结果后再决定是否重跑。"),
    "E2E_014": ("执行已取消", "先核查已执行的操作和清理记录，不能据此认定业务失败。"),
    "E2E_016": ("步骤配置或执行异常", "对照执行时版本核对动作、参数和断言。"),
    "E2E_019": ("步骤变量不可用", "核对变量名、首次提取位置和执行环境中的登录配置。"),
}
API = {
    "PATH_MISSING": ("响应字段缺失", "核对断言路径、返回结构、空列表和错误分支。"),
    "VALUE_MISMATCH": ("接口返回值与预期不同", "核对对应业务对象、数据状态和单位。请先保留原预期。"),
    "TYPE_MISMATCH": ("返回类型与预期不同", "核对接口契约的类型和空值约定，避免直接放宽类型。"),
    "STATUS_MISMATCH": ("状态码断言未通过", "核对所选环境、接口契约、鉴权和原期待状态码。"),
    "NON_JSON": ("响应格式不符", "核对响应格式和网关错误，检查是否发生重定向。"),
    "CONTAINS_MISSING": ("响应未包含预期内容", "核对响应格式、业务分支和内容断言。"),
    "SCHEMA_MISMATCH": ("响应结构与契约不符", "核对字段、嵌套结构和接口契约版本。"),
}


def web_code(value):
    return value if isinstance(value, str) and re.fullmatch(r"E2E_0[0-9]{2}", value) else "UNKNOWN"


def action_name(value):
    name = str(value).removeprefix("cleanup:")
    if name not in ACTIONS and value not in ("cleanup:result", "repeat:round"):
        return "unknown"
    return value


def _number(value, low=1, high=2**53 - 1):
    return value if type(value) is int and low <= value <= high else None


def _api_rows(db):
    r = ExecutionResult
    diag = r.response_snapshot[KEY]
    # 按执行结果主键还原执行位置。相同用例在一条业务链中可以出现多次。
    previous = aliased(ExecutionResult)
    position = (
        select(func.count(previous.id) + 1)
        .where(previous.execution_id == r.execution_id, previous.id < r.id)
        .correlate(r)
    )
    occurrence = position.where(previous.case_id == r.case_id)
    return db.query(
        position.scalar_subquery().label("position"),
        occurrence.scalar_subquery().label("occurrence"),
        r.id,
        r.execution_id.label("run_id"),
        r.status,
        r.case_id.label("asset_id"),
        integer_field(r.request_snapshot, "$.case_version").label("version"),
        r.response_snapshot["status_code"].as_integer().label("http"),
        integer_field(r.response_snapshot, f"$.{KEY}.version").label("schema"),
        integer_field(r.response_snapshot, f"$.{KEY}.failed_total").label("failures"),
        diag["http_status"].as_integer().label("diag_http"),
        integer_field(r.response_snapshot, f"$.{KEY}.items[0].assertion").label("assertion"),
        diag["items"][0]["reason"].as_string().label("reason"),
        Execution.environment_id,
        Execution.execution_mode,
    ).join(Execution, Execution.id == r.execution_id)


def _web_rows(db):
    r = E2EStepResult
    return db.query(
        r.id,
        r.run_id,
        r.status,
        r.scenario_id.label("asset_id"),
        r.scenario_version.label("version"),
        r.phase,
        r.round,
        r.actual["sub_index"].as_integer().label("sub_index"),
        r.action,
        r.step_index,
        r.error_code,
        E2ERun.environment_id,
    ).join(E2ERun, E2ERun.id == r.run_id)


def _identify(row, kind):
    info = dict(
        run_id=row.run_id,
        result_id=row.id,
        status=row.status,
        version=_number(row.version),
        asset_id=_number(row.asset_id),
        environment_id=row.environment_id,
    )
    if kind == "api":
        http = _number(row.http, 100, 599)
        assertion = _number(row.assertion, 1, 10000)
        valid = (
            row.schema == 1
            and _number(row.failures)
            and assertion
            and isinstance(row.reason, str)
            and row.reason in API
            and (row.diag_http is None or row.diag_http == http)
        )
        # HTTP 2xx/3xx 本身无法解释失败，尤其不能据此推荐已关联的历史缺陷。
        code = row.reason if valid else f"HTTP_{http}" if http and http >= 400 else "UNKNOWN"
        info.update(
            code=code,
            http=http,
            assertion=assertion if valid else None,
            step=row.position,
            occurrence=row.occurrence,
            action="sequence" if row.execution_mode == "sequence" else "independent",
        )
    else:
        phase = row.phase if row.phase in ("setup", "main", "teardown") else "unknown"
        info.update(
            phase=phase,
            action=action_name(row.action),
            step=row.step_index + 1,
            round=_number(row.round, 0, 1000),
            sub_index=_number(row.sub_index, 0, 1000),
            code=web_code(row.error_code),
        )
    return info


def _observations(db, row, info, ref):
    facts, checks = [], []
    if ref.kind == "api":
        first = (
            db.query(ExecutionResult.id)
            .filter(
                ExecutionResult.execution_id == ref.run_id,
                ExecutionResult.id < row.id,
                ExecutionResult.status.in_(("failed", "error")),
            )
            .order_by(ExecutionResult.id)
            .first()
        )
        if first and info["action"] == "sequence":
            checks.append(f"顺序链更早的结果 #{first.id} 未通过。先排查前置步骤，后续请求可能未发出。")
        facts.append(f"执行 #{ref.run_id} · 结果 #{row.id} · 第 {info['step']} 步")
        if info["action"] == "sequence" and info["occurrence"] > 1:
            facts.append(f"本链第 {info['occurrence']} 次调用此用例")
        if info["http"]:
            facts.append(f"HTTP {info['http']}")
        if info["assertion"] is not None:
            facts.append(f"断言序号 {info['assertion']}")
        title, hint = API.get(
            info["code"], ("接口执行异常" if row.status == "error" else "接口校验未通过", "缺少可核实的断言差异，请对照执行原件和当时的用例版本。")
        )
        if info["http"] in (401, 403):
            checks.append("检查测试账号权限和凭据是否仍有效。不要把凭据粘贴进缺陷记录。")
        elif info["http"] and info["http"] >= 500:
            checks.append("服务返回 5xx，请核对同一时段的服务端记录及依赖可用性。")
        if info["action"] == "sequence":
            checks.append("复测保留业务链顺序与提取依赖。若已写入数据，先确认清理情况。")
    else:
        phase = {"setup": "前置", "main": "主体", "teardown": "后置"}.get(info["phase"], "阶段未记录")
        action = info["action"]
        if action.startswith("cleanup:") or info["phase"] == "teardown":
            checks.append("存在清理风险。请先回查测试数据，确认恢复后再执行。")
        if action.startswith("cleanup:") and row.step_index >= 100:
            position = "清理结果" if action == "cleanup:result" else f"清理第 {row.step_index-99} 步"
        else:
            position = f"第 {row.step_index+1} 步"
        if info["round"]:
            position += f" · 第 {info['round']} 轮"
            if info["sub_index"] is not None:
                position += f" · 子步骤 {info['sub_index'] + 1}"
        facts.extend([f"执行 #{ref.run_id} · 步骤记录 #{row.id}", f"{phase} · {position} · {action}"])
        title, hint = WEB.get(info["code"], ("浏览器执行异常", "核对失败前后步骤和原始证据。错误码不足以确定原因。"))
    checks.insert(0, hint)
    if info["asset_id"]:
        name = "用例" if ref.kind == "api" else "场景"
        facts.append(
            f"{name} #{info['asset_id']} · " + (f"v{info['version']}" if info["version"] else "未记录版本")
        )
    if info["code"] != "UNKNOWN" and not info["code"].startswith("HTTP_"):
        facts.append(info["code"])
    return title, facts, checks


def inspect(db, ref):
    web = ref.kind == "web"
    model = E2ERun if web else Execution
    run = db.get(model, ref.run_id)
    pid = None if ref.project_id == -1 else ref.project_id
    if not run or run.project_id != pid:
        raise HTTPException(404, "当前项目找不到该执行")
    if run.status not in {"failed", "error", "completed", "interrupted", "cancelled"}:
        raise HTTPException(409, "请等待执行结束后再查看失败证据")
    query = (
        _web_rows(db).filter(
            E2EStepResult.run_id == run.id,
            E2EStepResult.step_index >= 0,
            E2EStepResult.status.in_(("failed", "error")),
        )
        if web
        else _api_rows(db).filter(
            ExecutionResult.execution_id == run.id, ExecutionResult.status.in_(("failed", "error"))
        )
    )
    column = E2EStepResult.id if web else ExecutionResult.id
    if ref.result_id:
        query = query.filter(column == ref.result_id)
    row = query.order_by(column).first()
    if not row:
        raise HTTPException(404, "此执行没有对应的失败或异常明细")
    info = _identify(row, ref.kind)
    title, facts, checks = _observations(db, row, info, ref)
    project = db.get(Project, pid) if pid else None
    return dict(
        **info,
        kind=ref.kind,
        project_id=ref.project_id,
        title=title,
        facts=facts,
        checks=checks,
        active=bool(project and project.status == "active"),
    )


def history(db, info):
    """只在同项目、同资产的历史失败中找同类记录。先限制候选行，页面明确检索窗口。"""
    pid, aid = info["project_id"], info["asset_id"]
    if not info["active"] or not aid or info["code"] == "UNKNOWN":
        return [], False
    if info["kind"] == "api":
        candidates = (
            _api_rows(db)
            .filter(
                Execution.project_id == pid,
                Execution.id < info["run_id"],
                Execution.status.in_(("completed", "failed", "error", "cancelled", "interrupted")),
                ExecutionResult.status == info["status"],
                ExecutionResult.case_id == aid,
            )
            .order_by(Execution.id.desc(), ExecutionResult.id.desc())
        )
        fields = ("action", "code", "http", "assertion")
        if info["action"] == "sequence":
            fields += ("step", "occurrence")
    else:
        if (
            info["phase"] == "unknown"
            or info["action"] == "unknown"
            or info["round"] is None
            or info["round"]
            and info["sub_index"] is None
        ):
            return [], False
        candidates = (
            _web_rows(db)
            .filter(
                E2ERun.project_id == pid,
                E2ERun.id < info["run_id"],
                E2ERun.status.in_(("failed", "error", "cancelled", "interrupted")),
                E2EStepResult.status == info["status"],
                E2EStepResult.scenario_id == aid,
                E2EStepResult.phase == info["phase"],
                E2EStepResult.step_index == info["step"] - 1,
            )
            .order_by(E2ERun.id.desc(), E2EStepResult.id.desc())
        )
        fields = ("action", "code", "phase", "step", "round", "sub_index")
    rows = candidates.limit(101).all()
    result = []
    for row in rows[:100]:
        entry = _identify(row, info["kind"])
        if not all(info[k] == entry[k] for k in fields):
            continue
        result.append(entry)
    return result, len(rows) > 100
