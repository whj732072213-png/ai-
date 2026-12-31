"""E2E 场景结构校验与写操作判定（33 号 §4.4 · 34 号 §9.1/§9.2）。

白名单注意：ACTIONS / LOCATOR_TYPES 必须与 e2e-runner/src/schema.mjs 保持同步——
Runner 实现能力是唯一事实来源，后端校验是保存/审核前的第二道门（防不可执行场景入库）。
"""
import re
from urllib.parse import urlsplit

from app.core.url_guard import SecurityError, validate_target
from app.e2e.templates import template_issues

# 与 e2e-runner/src/schema.mjs 同步
ACTIONS = {
    "navigate",
    "click",
    "fill",
    "select_option",
    "reload",
    "wait_for",
    "assert_visible",
    "assert_text",
    "assert_count",
    "assert_url",
    # T1.3（49 号 1a）：最小交互集 + 表格/弹窗专用动作
    "check",
    "uncheck",
    "check_table_row",
    "click_table_row",
    "select_modal_row",
    "check_all_visible",
    # T2.2（49 号 1b）：固定次数循环
    "repeat",
    # 47 号遗留 T4a/T4b（2026-12-10）：反向断言 + 悬停
    "assert_hidden",
    "hover",
    # 2026-12-10：断言输入框/下拉当前值（Directus 下拉值无文本节点时用它；可提取为变量）
    "assert_value",
}
# T2.2：循环次数系统上限（与 schema.mjs REPEAT_MAX_TIMES 双端一致）
REPEAT_MAX_TIMES = 20
WAIT_STATES = {"visible", "attached", "hidden", "detached"}
LOCATOR_TYPES = {"role", "label", "placeholder", "text", "test_id", "css", "xpath"}
ASSERT_ACTIONS = {"assert_visible", "assert_text", "assert_count", "assert_url", "assert_hidden", "assert_value"}
# 非隔离执行只允许无主动交互的动作。显式白名单不随 ACTIONS 扩展而自动放行。
# 这不是业务只读证明：页面加载脚本及目标服务自身仍可能产生副作用。
OBSERVATION_ACTIONS = {
    "navigate", "reload", "wait_for", "assert_visible", "assert_text", "assert_count",
    "assert_url", "assert_hidden", "assert_value",
}
TARGET_REQUIRED_ACTIONS = ACTIONS - {"navigate", "reload", "assert_url"}

# T1.2（49 号 1a）：Scope 作用域与 Match 匹配策略（与 e2e-runner/src/locator.mjs 双端同步）
SCOPE_TYPES = {"modal", "row", "card", "container"}
MATCH_VALUES = {"unique", "first", "last", "nth"}
# match 只允许常规操作类动作；scope 额外允许 check_all_visible（批量勾选限定容器）
# T4b（47 号遗留，2026-12-10）：hover 属交互类动作，允许 match（nth/first 消歧）与 scope（弹窗/行内悬停）
SCOPE_MATCH_ACTIONS = {"click", "fill", "select_option", "check", "uncheck", "hover"}
SCOPE_ACTIONS = SCOPE_MATCH_ACTIONS | {"check_all_visible"}

# T1.3（独立评审 P1-3 写门禁分类表）：勾选/行内点击/弹窗选行无法确认只读语义 →
# 无条件按写操作处理（服务端最终裁定，只升不降，门禁不放松）。
ALWAYS_WRITE_ACTIONS = {
    "check",
    "uncheck",
    "check_table_row",
    "click_table_row",
    "select_modal_row",
    "check_all_visible",
}

# T2.1（49 号 1b）：条件执行 when（第一期五种条件，不支持任意表达式）
WHEN_CONDITIONS = {"visible", "not_visible", "exists", "count_gt", "count_eq"}
WHEN_COUNT_CONDITIONS = {"count_gt", "count_eq"}

# 阶段一 T2（2026-12-11）：普通 action 未知字段必须拒绝（与 e2e-runner/src/schema.mjs
# STEP_FIELDS_BASE/GLOBAL 双端一致）。scope/match/index/when/extract 属于全动作可出现的可选
# 字段——它们的动作资格由下方专属校验负责（保留专属报错文案）；其余字段白名单化，
# 命中即报 E2E_016 可读错误（含步骤序号与字段名），不得静默忽略。
STEP_FIELDS_BASE: dict[str, set[str]] = {
    "navigate": {"url"},
    "reload": set(),
    "assert_url": {"expected"},
    "wait_for": {"target", "state"},
    "assert_visible": {"target"},
    "assert_hidden": {"target", "expected"},  # expected 有专属报错（不接受 expected 字段）
    "assert_text": {"target", "expected", "exact"},  # exact：runner 支持精确/包含切换
    "assert_count": {"target", "expected"},
    "assert_value": {"target", "expected", "exact"},
    "click": {"target"},
    "fill": {"target", "value"},
    "select_option": {"target", "value"},
    "check": {"target"},
    "uncheck": {"target"},
    "hover": {"target"},
    "check_table_row": {"row", "target"},
    "click_table_row": {"row", "target"},
    "select_modal_row": {"target", "modal"},
    "check_all_visible": {"target"},
}
STEP_FIELDS_GLOBAL = {"action", "scope", "match", "index", "when", "extract"}

# 写操作关键词（服务端最终裁定；客户端只能显式升高，不能降低，34 §9.1 / R1 P1-02）。
# 中文按子串匹配；英文按词边界匹配，避免 "address" 命中 "add" 之类的误报。
WRITE_KEYWORDS = (
    "保存", "提交", "新增", "创建", "删除", "禁用", "启用", "恢复", "确认",
    "通过", "驳回", "拆分", "合并", "重新生成", "生成", "审核", "发布", "审批",
    "锁定", "执行", "导入", "上传", "重置", "清空", "撤销",
    "save", "submit", "create", "add", "delete", "remove", "update", "disable",
    "enable", "restore", "confirm", "approve", "reject", "split", "merge",
    "generate", "review", "publish", "lock", "run", "execute", "import",
    "upload", "reset", "clear",
)

# 普通导航/只读动作词：role=link 或 css/test_id 命中这些词时，不按“未知点击”保守升级。
NAVIGATION_KEYWORDS = (
    "菜单", "列表", "详情", "返回", "首页", "导航", "查看", "刷新", "取消", "关闭",
    "menu", "list", "detail", "back", "home", "nav", "view", "refresh", "cancel", "close",
)


def _non_empty(value) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _string_fields(value):
    """递归产出对象内全部字符串叶子（模板静态校验扫描范围，与 schema.mjs collectStrings 镜像）。"""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _string_fields(item)
    elif isinstance(value, list):
        for item in value:
            yield from _string_fields(item)


def missing_login_settings(snapshots: list[dict], auth: dict) -> dict[int, str]:
    """只检查实际使用的登录占位符，允许同名上游提取量，不连接网站或解密凭证。"""
    available = set()
    if auth.get("mode") == "form":
        if auth.get("username"):
            available.add("auth_username")
        if auth.get("password_encrypted"):
            available.add("auth_password")
    missing = {}
    for index, scene in enumerate(snapshots):
        for step in [*(scene.get("steps") or []), *(scene.get("cleanup_steps") or [])]:
            if not isinstance(step, dict):
                continue
            for value in _string_fields(step):
                for name, label in (("auth_username", "账号"), ("auth_password", "密码")):
                    if "${" + name + "}" in value and name not in available:
                        missing[index] = f"当前环境未设置步骤所需的表单登录{label}，请核对环境配置"
            for item in [step, *(step.get("steps") or [])]:
                if isinstance(item, dict) and isinstance(item.get("extract"), dict):
                    available.add(item["extract"].get("as"))
    return missing


def _locator_errors(target) -> list[str]:
    """定位器结构错误（不含步骤标签前缀）；供 target 与 scope.locator 复用。"""
    if not isinstance(target, dict):
        return ["定位器必须是对象"]
    errors: list[str] = []
    target_type = target.get("type")
    if target_type not in LOCATOR_TYPES:
        errors.append(f"定位器类型不支持: {target_type}")
        return errors
    if target_type == "role":
        if not _non_empty(target.get("role")):
            errors.append("role 定位器缺少 role")
    elif target_type == "test_id":
        if not _non_empty(target.get("value")):
            errors.append("test_id 定位器缺少 value")
    elif not _non_empty(target.get("name")):
        errors.append(f"{target_type} 定位器缺少 name")
    if target.get("exact") is not None and not isinstance(target.get("exact"), bool):
        errors.append("定位器 exact 必须是布尔值")
    return errors


def _count_value(value) -> bool:
    # Python 的 bool 属于 int，但浏览器不能把勾选值当作下标或数量。
    return type(value) is int and 0 <= value <= 2**53 - 1


def validate_scenario_structure(steps, cleanup_steps=None) -> list[str]:
    """保存、审核、预检和执行均检查两个阶段，保留清理自己的编号。"""
    errors = validate_scenario_steps(steps)
    if cleanup_steps is not None and cleanup_steps != []:
        errors.extend("清理" + message for message in validate_scenario_steps(cleanup_steps))
        # 清理按单步执行，不能到主体已写入数据之后才发现无法执行循环。
        if isinstance(cleanup_steps, list):
            for index, row in enumerate(cleanup_steps, start=1):
                if isinstance(row, dict) and row.get("action") == "repeat":
                    errors.append(f"清理第 {index} 步不支持循环，请改为逐步清理")
    return errors


def validate_scenario_steps(steps) -> list[str]:
    """结构校验：返回错误列表（空 = 通过）。"""
    errors: list[str] = []
    if not isinstance(steps, list) or not steps:
        return ["场景必须包含至少一个步骤"]
    for index, step in enumerate(steps, start=1):
        label = f"第 {index} 步"
        if not isinstance(step, dict):
            errors.append(f"{label}必须是对象")
            continue
        action = step.get("action")
        if not isinstance(action, str) or action not in ACTIONS:
            errors.append(f"{label} action 不支持: {action}")
            continue
        # T2.2 固定次数循环：repeat 步骤只允许 action/times/steps；子步骤递归校验（禁止嵌套）
        if action == "repeat":
            for key in step.keys():
                if key not in ("action", "times", "steps"):
                    errors.append(f"{label} repeat 步骤不允许字段: {key}")
            if not (_count_value(step.get("times")) and 1 <= step["times"] <= REPEAT_MAX_TIMES):
                errors.append(f"{label} repeat 的 times 必须是 1..{REPEAT_MAX_TIMES} 的整数")
            sub_steps = step.get("steps")
            if not isinstance(sub_steps, list) or not sub_steps:
                errors.append(f"{label} repeat 必须包含至少一个子步骤（steps）")
            else:
                for sub_index, sub in enumerate(sub_steps, start=1):
                    if isinstance(sub, dict) and sub.get("action") == "repeat":
                        errors.append(f"{label} 子步骤不允许嵌套 repeat")
                    # 子步骤走同一套校验（模板/scope/match/when/表格动作等），标签带子步骤序号
                    sub_errors = validate_scenario_steps([sub])
                    errors.extend(
                        f"{label} 子步骤 {sub_index}：{error.replace(f'第 1 步 ', '')}"
                        for error in sub_errors
                        if error != "场景必须包含至少一个步骤"
                    )
            continue

        # 阶段一 T2（2026-12-11）：普通 action 未知字段必须拒绝（E2E_016，含步骤序号与字段名），
        # 与 schema.mjs 双端一致；不得静默忽略（历史脏数据在此得到可读报错与修复提示）。
        allowed_fields = STEP_FIELDS_GLOBAL | STEP_FIELDS_BASE.get(action, set())
        for key in step.keys():
            if key not in allowed_fields:
                errors.append(f"{label} {action} 不允许字段: {key}（E2E_016）")

        # T1.1 参数化数据模板静态校验（白名单与 e2e-runner/src/templates.mjs 双端同步；
        # 变量引用只查语法，存在性由 Runner 运行时 E2E_019 兜底）
        for text in _string_fields(step):
            errors.extend(f"{label} {issue}" for issue in template_issues(text))

        # T1.2 Scope/Match 结构校验（新字段全可选；scope 允许批量勾选动作，match 只允许常规操作）
        scope = step.get("scope")
        if scope is not None:
            if action not in SCOPE_ACTIONS:
                errors.append(f"{label} scope 只支持 {'/'.join(sorted(SCOPE_ACTIONS))} 动作")
            elif not isinstance(scope, dict):
                errors.append(f"{label} scope 必须是对象")
            else:
                if scope.get("type") not in SCOPE_TYPES:
                    errors.append(f"{label} scope.type 不支持: {scope.get('type')}")
                scope_locator = scope.get("locator")
                if not isinstance(scope_locator, dict):
                    errors.append(f"{label} scope 缺少 locator")
                else:
                    errors.extend(f"{label} scope {error}" for error in _locator_errors(scope_locator))
        match = step.get("match")
        if match is not None:
            if action not in SCOPE_MATCH_ACTIONS:
                errors.append(f"{label} match 只支持 {'/'.join(sorted(SCOPE_MATCH_ACTIONS))} 动作")
            else:
                if match not in MATCH_VALUES:
                    errors.append(f"{label} match 不支持: {match}（可选 {'/'.join(sorted(MATCH_VALUES))}；all 仅限批量动作，本阶段不开放）")
                if match == "nth" and not _count_value(step.get("index")):
                    errors.append(f"{label} match=nth 必须提供 index（≥0 的整数）")

        # T2.1 条件执行 when（可选；仅操作类动作；条件目标缺省=步骤自身 target）
        when = step.get("when")
        if when is not None:
            if action not in SCOPE_MATCH_ACTIONS:
                errors.append(f"{label} when 只支持 {'/'.join(sorted(SCOPE_MATCH_ACTIONS))} 动作")
            elif not isinstance(when, dict):
                errors.append(f"{label} when 必须是对象")
            else:
                condition = when.get("condition")
                if condition not in WHEN_CONDITIONS:
                    errors.append(f"{label} when.condition 不支持: {condition}")
                if condition in WHEN_COUNT_CONDITIONS and not _count_value(when.get("count")):
                    errors.append(f"{label} when.{condition} 必须提供 count（≥0 的整数）")
                if when.get("target") is not None:
                    errors.extend(f"{label} when {error}" for error in _locator_errors(when.get("target")))

        # 提取变量（38 号 F5）：只允许挂断言步骤，from 与动作一一对应，as 用安全变量名
        extract = step.get("extract")
        if "extract" in step:
            if not isinstance(extract, dict):
                errors.append(f"{label} extract 必须是对象")
            else:
                from_value = extract.get("from")
                expected_from = {"assert_text": "text", "assert_url": "url", "assert_count": "count", "assert_value": "value"}.get(action)
                if action not in ("assert_text", "assert_url", "assert_count", "assert_value") or from_value != expected_from:
                    errors.append(f"{label} extract.from 只允许 {action} 对应取值 {expected_from}")
                as_value = extract.get("as")
                if not (isinstance(as_value, str) and re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,31}$", as_value)):
                    errors.append(f"{label} extract.as 必须是变量名（字母/下划线开头，≤32 字符）")

        if action == "navigate":
            if not _non_empty(step.get("url")):
                errors.append(f"{label} navigate 缺少 url")
            continue
        if action == "reload":
            continue
        if action == "assert_url":
            if not _non_empty(step.get("expected")):
                errors.append(f"{label} assert_url 缺少 expected")
            continue
        if action == "wait_for":
            state = step.get("state", "visible")
            if state not in WAIT_STATES:
                errors.append(f"{label} wait_for 的 state 不支持: {state}")
            # 继续走 target 校验（wait_for 必须有定位器）

        # T1.3 表格/弹窗动作：字段语义与常规动作不同，单独校验
        if action in ("check_table_row", "click_table_row"):
            row = step.get("row")
            if not isinstance(row, dict):
                errors.append(f"{label} {action} 缺少 row（行标志定位器）")
                continue
            errors.extend(f"{label} row {error}" for error in _locator_errors(row))
            if action == "click_table_row":
                row_target = step.get("target")
                if not isinstance(row_target, dict):
                    errors.append(f"{label} click_table_row 缺少 target（行内按钮定位器）")
                else:
                    errors.extend(f"{label} {error}" for error in _locator_errors(row_target))
            elif step.get("target") is not None:
                errors.extend(f"{label} {error}" for error in _locator_errors(step.get("target")))
            continue
        if action == "select_modal_row":
            row_flag = step.get("target")
            if not isinstance(row_flag, dict):
                errors.append(f"{label} select_modal_row 缺少 target（行标志定位器）")
                continue
            errors.extend(f"{label} {error}" for error in _locator_errors(row_flag))
            if step.get("modal") is not None:
                errors.extend(f"{label} modal {error}" for error in _locator_errors(step.get("modal")))
            continue
        if action == "check_all_visible":
            if step.get("target") is not None:
                errors.extend(f"{label} {error}" for error in _locator_errors(step.get("target")))
            continue

        target = step.get("target")
        if not isinstance(target, dict):
            errors.append(f"{label} 缺少 target")
            continue
        target_errors = _locator_errors(target)
        if target_errors:
            errors.extend(f"{label} {error}" for error in target_errors)
            continue

        if action == "fill":
            if not isinstance(step.get("value"), str):
                errors.append(f"{label} fill 的 value 必须是字符串")
        elif action == "select_option":
            if not _non_empty(step.get("value")):
                errors.append(f"{label} select_option 缺少 value")
        elif action == "assert_text":
            if not isinstance(step.get("expected"), str) or (step.get("exact") is not True and not step["expected"].strip()):
                errors.append(f"{label} assert_text 缺少 expected")
        elif action == "assert_count":
            if not _count_value(step.get("expected")):
                errors.append(f"{label} assert_count 的 expected 必须是非负整数")
        elif action == "assert_hidden":
            # T4a（47 号遗留，2026-12-10）：反向断言，目标不可见即通过；不接受 expected（与 schema.mjs 双端一致）
            if step.get("expected") is not None:
                errors.append(f"{label} assert_hidden 不接受 expected 字段")
        elif action == "assert_value":
            # 2026-12-10：断言输入框/下拉当前值（读到 inputValue）
            if not isinstance(step.get("expected"), str) or (step.get("exact") is False and not step["expected"].strip()):
                errors.append(f"{label} assert_value 缺少 expected")

    return errors


def requires_write_effective(steps, cleanup_steps) -> bool:
    """写操作判定包含清理步骤：清理里的删除/保存同样会改业务数据，必须纳入隔离与审核门禁。"""
    return compute_requires_write(steps or []) or compute_requires_write(cleanup_steps or [])


def compute_requires_isolation(steps) -> bool:
    """主动交互或未知结构必须隔离，不用文案推断点击/输入/悬停的业务副作用。

    与 requires_write 分离：未知交互不自动宣称已识别写操作，也不凭此强制清理或
    撤销历史审核。条件执行、定位器、循环模式均不能降低静态隔离要求。
    """
    if not isinstance(steps, list):
        return True
    for step in steps:
        if not isinstance(step, dict):
            return True
        action = step.get("action")
        if not isinstance(action, str):
            return True
        if action == "repeat":
            children = step.get("steps")
            if not children or compute_requires_isolation(children):
                return True
        elif action not in OBSERVATION_ACTIONS:
            return True
    return False


def scenario_has_assertion(steps) -> bool:
    for s in steps:
        if not isinstance(s, dict):
            continue
        if s.get("action") == "repeat":
            if scenario_has_assertion(s.get("steps") or []):
                return True
            continue
        if s.get("action") in ASSERT_ACTIONS:
            return True
    return False


def _target_text(target: dict) -> str:
    """定位器上所有可读文本（test_id 的文案在 value，css 的 name 是选择器）。"""
    parts = []
    for key in ("name", "value", "role"):
        value = target.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
    return " ".join(parts)


def _has_keyword(text: str, keywords) -> bool:
    lowered = text.lower()
    for keyword in keywords:
        if keyword.isascii():
            if re.search(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])", lowered):
                return True
        elif keyword in text:
            return True
    return False


def compute_requires_write(steps) -> bool:
    """服务端写操作启发式（最终裁定的基础）。

    规则（R1 P1-02 + T1.3 独立评审 P1-3）：
    - T1.3 新增交互动作（check/uncheck/check_table_row/click_table_row/select_modal_row/check_all_visible）
      无法确认只读语义 → 无条件按写处理（门禁不放松）；
    - 任意步骤的目标文案命中写操作词 → 写；
    - click 且定位器为 css/test_id、文案没有导航语义 → 保守按写处理（CSS #submit 不能算安全）；
    - role=link / 导航文案 → 不因“没有中文文案”升级；
    - fill 不单独认定写；select_option 只有文案命中写词才认定（避免无差别误判）。
    """
    for step in steps:
        if not isinstance(step, dict):
            continue
        action = step.get("action")
        if action == "repeat":
            # T2.2：循环的写风险 = 子步骤的写风险（递归）
            if compute_requires_write(step.get("steps") or []):
                return True
            continue
        if action in ALWAYS_WRITE_ACTIONS:
            return True
        if action not in ("click", "select_option"):
            continue
        target = step.get("target")
        if not isinstance(target, dict):
            continue
        text = _target_text(target)
        if text and _has_keyword(text, WRITE_KEYWORDS):
            return True
        if action != "click":
            continue
        locator_type = target.get("type")
        if locator_type in ("css", "test_id") and not _has_keyword(text, NAVIGATION_KEYWORDS):
            # 无法从 CSS/test_id 判断只读语义 → 保守按写处理；
            # 命中导航词（#nav-home 等）时保留只读，避免所有菜单点击都被判写。
            return True
    return False


def validate_scenario_quality(steps, requires_write: bool, cleanup_steps) -> list[str]:
    """完整性校验（33 号 §4.4；approve 门禁）。"""
    errors: list[str] = []
    if not scenario_has_assertion(steps):
        errors.append("场景必须包含至少一个断言步骤（禁止无断言场景进入 Approved）")
    if requires_write and not (isinstance(cleanup_steps, list) and cleanup_steps):
        errors.append("写操作场景必须配置清理步骤（cleanup_steps），保护测试数据")
    return errors


def web_origin(value: str) -> str | None:
    try:
        parsed = urlsplit(value)
    except Exception:  # noqa: BLE001
        return None
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc.lower()}"


def validate_environment_targets(base_url: str, allow_origins: list) -> list[str]:
    """环境网络配置预校验（34 §9.2）：每个条目按 url_guard 显式授权语义校验。
    不启用全局 allow_private_networks；本机/内网靶子通过显式条目放行（url_guard 语义）。"""
    errors: list[str] = []
    origins = list(allow_origins or [])
    targets = [base_url] + origins
    for target in targets:
        if not _non_empty(target):
            errors.append("网络目标不能为空")
            continue
        try:
            parsed_host = target.split("://")[1].split("/")[0].split(":")[0] if "://" in target else target
            validate_target(target, base_host=None, allow_hosts=[parsed_host], allow_private=False)
        except SecurityError as error:
            errors.append(f"网络目标校验失败: {target}（{error}）")
        except Exception:  # noqa: BLE001
            errors.append(f"网络目标格式非法: {target}")
    return errors
