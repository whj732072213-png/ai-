"""源码辅助的受控探索（docs/plans/34 §6 · 35 轮次 6/WP4 · 0030 多目标化）。

目标：对拥有前端源码的产品，静态解析「路由 → 页面控件/事件 → handler → 前端 API 调用 → 后端 API 注册」
关系链，自动提出冒烟级候选路径（候选永远只是 Draft 素材，不自动审核、不自动执行）。

多目标（0030）：内置项目沿用平台默认布局（模块常量）；其他项目经 `e2e_source_config`
配置仓库根/路由文件/视图目录/API 目录/后端路由文件后，`scan_source(...)` 按配置扫描。

边界（34 §6.1）：
- 只扫描配置的注册范围（路径仅限配置仓库根内）；排除 .env/密钥/storage/node_modules/dist
  （本实现只读具体文件，天然无此风险）；
- 只读路径自动建议；写操作（POST/PUT/PATCH/DELETE 或写操作动词按钮）候选 require_review；
- 预期答案来源：候选只给步骤骨架与来源证据，断言由人工补充（完整性门禁在 approve 兜底）。

实现约束：仅用正则/行扫描做结构层解析（AGENTS.md 不加依赖；34 §6.4 数据治理默认仅结构层）。
"""
import hashlib
import re
import subprocess
from pathlib import Path

from app.core.config import BACKEND_ROOT

REPO_ROOT = BACKEND_ROOT.parent
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"
ROUTES_FILE = FRONTEND_SRC / "router" / "routes.ts"
VIEWS_DIR = FRONTEND_SRC / "views"
API_DIR = FRONTEND_SRC / "api"
BACKEND_ROUTE_FILES = [
    (BACKEND_ROOT / "app" / "api" / "routes.py", "/api"),
    (BACKEND_ROOT / "app" / "api" / "e2e.py", "/api/e2e"),
]

ROUTE_ENTRY_RE = re.compile(r"^\s*(path|name|component):\s*(.+)$")
COMPONENT_RE = re.compile(r'import\("@/views/([^"]+)"\)')
EVENT_RE = re.compile(r"@(click|submit|change|input|dblclick)(?:\.[\w.]+)?=\"([^\"]+)\"")
FUNC_DEF_RE = re.compile(r"(?:async\s+)?function\s+(\w+)\s*\(")
CONST_FN_RE = re.compile(r"const\s+(\w+)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>")
API_IMPORT_RE = re.compile(r'import\s*\{([^}]*)\}\s*from\s*["\']@/api/(\w+)["\']', re.DOTALL)
API_CALL_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\s*\(")
EXPORT_FN_RE = re.compile(r"^\s*export\s+(?:async\s+)?function\s+(\w+)\s*\(")
EXPORT_START_RE = re.compile(r"^\s*export\s+(?:async\s+)?(?:function|const)\s+(\w+)")
EXPORT_CONST_FN_RE = re.compile(
    r"^\s*export\s+const\s+(\w+)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>"
)
HTTP_CALL_RE = re.compile(r"http\.(get|post|put|patch|delete)\s*(?:<[^>]*>)?\(\s*[`\"']([^`\"']+)[`\"']")
WRAPPER_CALL_RE = re.compile(r"\b(get|post|put|patch|delete)\s*(?:<[^>]*>)?\(\s*[`\"']([^`\"']+)[`\"']")
BACKEND_ROUTE_RE = re.compile(r'@(?:e2e_)?router\.(get|post|put|patch|delete)\("([^"]+)"')
WRITE_KEYWORDS = ("保存", "提交", "新增", "创建", "删除", "禁用", "启用", "恢复", "确认", "通过", "驳回", "拆分", "合并", "生成", "审核", "发布", "审批", "锁定", "执行")
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _git_commit(repo_root: Path | None = None) -> str:
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(root), check=True, capture_output=True, text=True
        ).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def _fingerprint(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _normalize_api_path(path: str) -> str:
    """参数名归一：/requirements/{requirement_id}/restore 与 /requirements/${id}/restore
    → /requirements/{}/restore（跨端精确匹配口径）。"""
    return re.sub(r"\$\{[^}]*\}", "{}", re.sub(r"\{[^}]*\}", "{}", path))


def _safe_in_root(repo_root: Path, rel_path: str) -> Path | None:
    """相对路径必须在仓库根内（防 ../ 越界）；返回解析后的绝对路径，越界返回 None。"""
    try:
        resolved = (Path(repo_root) / rel_path).resolve()
    except Exception:  # noqa: BLE001
        return None
    if not resolved.is_relative_to(Path(repo_root).resolve()):
        return None
    return resolved


def _parse_routes(routes_file: Path | None = None) -> list[dict]:
    """routes.ts 菜单路由 → [{path, name, view}]（component 为字符串字面量 import，静态可解析）。"""
    routes = []
    if routes_file is None:
        return routes
    path_file = Path(routes_file) if not isinstance(routes_file, Path) else routes_file
    if not path_file.exists():
        return routes
    current: dict = {}
    for line in path_file.read_text(encoding="utf-8").splitlines():
        match = ROUTE_ENTRY_RE.match(line)
        if match:
            key, value = match.group(1), match.group(2).strip().rstrip(",")
            if key == "path":
                current = {"path": value.strip('"'), "line": 0}
            elif key == "name" and current:
                current["name"] = value.strip('"')
            elif key == "component" and current:
                component_match = COMPONENT_RE.search(value)
                if component_match:
                    current["view"] = component_match.group(1)
                    routes.append(current)
                    current = {}
    return routes


def _parse_view(view: Path) -> dict:
    """.vue 结构层：模板事件 → handler 名；script 中 handler 定义行、api 导入与调用行。"""
    result = {"events": [], "handlers": {}, "api_imports": {}, "api_calls": []}
    if not view.exists():
        return result
    text = view.read_text(encoding="utf-8")
    lines = text.splitlines()
    for line_no, line in enumerate(lines, start=1):
        for event_match in EVENT_RE.finditer(line):
            handler_expr = event_match.group(2).strip()
            handler_name = handler_expr.split("(")[0].strip()
            if handler_name:
                result["events"].append(
                    {"event": event_match.group(1), "handler": handler_name, "expr": handler_expr, "line": line_no}
                )
        func_match = FUNC_DEF_RE.search(line) or CONST_FN_RE.search(line)
        if func_match:
            name = func_match.group(1)
            if name not in result["handlers"]:
                result["handlers"][name] = line_no
    # api 导入常为多行花括号结构：对全文用 DOTALL 匹配
    for import_match in API_IMPORT_RE.finditer(text):
        fns = [part.strip() for part in import_match.group(1).split(",") if part.strip()]
        module = import_match.group(2)
        for fn in fns:
            result["api_imports"][fn] = module
    # handler 体内的 api 调用：只扫描该函数自身的大括号范围，避免跨到下一个 handler 误配。
    seen_calls = set()
    for handler_name, def_line in result["handlers"].items():
        end_line = _handler_end(lines, def_line)
        for line_no in range(def_line, end_line + 1):
            for call_match in API_CALL_RE.finditer(lines[line_no - 1]):
                fn = call_match.group(1)
                if fn not in result["api_imports"]:
                    continue
                key = (handler_name, fn, line_no)
                if key in seen_calls:
                    continue
                seen_calls.add(key)
                result["api_calls"].append(
                    {"handler": handler_name, "api_fn": fn, "module": result["api_imports"][fn], "line": line_no}
                )
    return result


def _handler_end(lines: list[str], def_line: int) -> int:
    """从 1-based 定义行起找匹配的大括号结束行；无大括号（表达式箭头）退化为向后 2 行。"""
    depth = 0
    seen = False
    for index in range(def_line - 1, min(len(lines), def_line - 1 + 80)):
        for char in lines[index]:
            if char == "{":
                depth += 1
                seen = True
            elif char == "}":
                depth -= 1
        if seen and depth <= 0:
            return index + 1
    return min(len(lines), def_line + 2)


def _extract_api_call(lines: list[str], start: int) -> tuple[str, str, int] | None:
    """从 export 定义起向后找第一个 API 调用；支持跨行签名/跨行路径。"""
    call_re = re.compile(r"(?:http\.)?(get|post|put|patch|delete)\s*(?:<.*>)?\(")
    path_re = re.compile(r"[`\"']([^`\"']+)[`\"']")
    end = min(len(lines), start + 25)
    for index in range(start, end):
        if index > start and EXPORT_START_RE.match(lines[index]):
            return None
        match = call_re.search(lines[index])
        if not match:
            continue
        for probe in range(index, min(index + 4, len(lines))):
            path_match = path_re.search(lines[probe])
            if path_match:
                return match.group(1).upper(), path_match.group(1), probe + 1
    return None


def _parse_api_functions(api_dir: Path | None = None, repo_root: Path | None = None) -> dict[str, dict]:
    """api/*.ts：export function / export const（含多行签名）→ API 方法与路径。"""
    functions: dict[str, dict] = {}
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    dir_path = Path(api_dir) if api_dir is not None else API_DIR
    if not dir_path.exists():
        return functions
    for api_file in dir_path.glob("*.ts"):
        if api_file.name == "http.ts":
            continue
        lines = api_file.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            stripped = line.lstrip()
            if stripped.startswith(("//", "*", "/*")):
                continue
            match = EXPORT_START_RE.search(line)
            if not match:
                continue
            call = _extract_api_call(lines, index)
            if call is None:
                continue
            method, path, line_no = call
            functions[f"{api_file.stem}.{match.group(1)}"] = {
                "method": method,
                "path": path,
                "file": str(api_file.relative_to(root)),
                "line": line_no,
            }
    return functions


def _parse_backend_routes(
    backend_route_files: list | None = None, repo_root: Path | None = None
) -> dict[str, dict]:
    """后端路由注册文件：{method, full_path} → 注册行号。"""
    routes: dict[str, dict] = {}
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    files = backend_route_files if backend_route_files is not None else BACKEND_ROUTE_FILES
    for entry in files:
        if isinstance(entry, dict):
            route_file = _safe_in_root(root, entry.get("file") or "")
            prefix = str(entry.get("prefix") or "")
        else:
            route_file = Path(entry[0])
            prefix = entry[1]
        if route_file is None or not route_file.exists():
            continue
        lines = route_file.read_text(encoding="utf-8").splitlines()
        for line_no, line in enumerate(lines, start=1):
            match = BACKEND_ROUTE_RE.search(line)
            if not match:
                continue
            path = f"{prefix}{match.group(2)}"
            key = f"{match.group(1).upper()} {_normalize_api_path(path)}"
            routes[key] = {
                "method": match.group(1).upper(),
                "path": path,
                "file": str(route_file.relative_to(root)),
                "line": line_no,
            }
    return routes


def _frontend_full_path(path: str) -> str:
    """前端 http 客户端 baseURL=/api；补前缀后与后端注册路径精确匹配。"""
    return path if path.startswith("/api/") else f"/api{path}"


def scan_source(
    repo_root: Path | str | None = None,
    routes_file: str | None = None,
    views_dir: str | None = None,
    api_dir: str | None = None,
    backend_route_files: list | None = None,
) -> dict:
    """执行一次源码扫描：返回 {commit, files, candidates, warnings}（调用方落库）。

    repo_root=None = 内置项目平台默认布局（模块常量）；
    repo_root 指定 = 多目标项目，各路径参数为相对仓库根的配置（None=未配置，跳过该环节，
    绝不回退到平台默认目录，避免跨仓库误读）。结构层问题不抛异常，以 warnings 产出。"""
    builtin = repo_root is None
    root = REPO_ROOT if builtin else Path(repo_root).expanduser().resolve()
    warnings: list[str] = []

    if builtin:
        path_routes: Path | None = Path(routes_file) if routes_file else ROUTES_FILE
        path_views: Path | None = Path(views_dir) if views_dir else VIEWS_DIR
        path_api: Path | None = Path(api_dir) if api_dir else API_DIR
        backend_entries = backend_route_files if backend_route_files is not None else BACKEND_ROUTE_FILES
    else:
        path_routes = _safe_in_root(root, routes_file) if routes_file else None
        path_views = _safe_in_root(root, views_dir) if views_dir else None
        path_api = _safe_in_root(root, api_dir) if api_dir else None
        backend_entries = backend_route_files or []

    if path_routes is None:
        warnings.append(f"路由文件未配置或超出仓库根范围（{routes_file or ''}）")
    elif not path_routes.exists():
        warnings.append(f"路由文件不存在（{routes_file}）——"
                       "该项目的源码结构可能不是 Vue3 + Vite 平台同款，无法自动发现")
    if path_views is None:
        warnings.append("未配置前端视图目录，无法解析页面组件")
    elif not path_views.exists():
        warnings.append(f"前端视图目录不存在（{views_dir}），无法解析页面组件")
    if path_api is None:
        warnings.append("未配置前端 API 目录，无法解析 API 调用")
    elif not path_api.exists():
        warnings.append(f"前端 API 目录不存在（{api_dir}），无法解析 API 调用")

    missing_backend: list[str] = []
    for entry in backend_entries:
        if isinstance(entry, dict):
            name = entry.get("file") or ""
            resolved = _safe_in_root(root, name)
        else:
            name = str(entry[0])
            resolved = Path(entry[0])
        if resolved is None or not resolved.exists():
            missing_backend.append(name)
    for name in missing_backend:
        warnings.append(f"后端路由文件不存在（{name}），候选将全部标记「接口未匹配」")

    commit = _git_commit(root)
    files: list[dict] = []
    candidates: list[dict] = []
    backend_routes = _parse_backend_routes(backend_entries, root)
    api_functions = _parse_api_functions(path_api, root) if path_api is not None else {}

    if path_routes is not None and path_routes.exists():
        files.append({"path": str(path_routes.relative_to(root)), "fingerprint": _fingerprint(path_routes)})
    for route in _parse_routes(path_routes if path_routes is not None and path_routes.exists() else None):
        view_path = (path_views or root) / f"{route.get('view', '')}"
        if not view_path.exists():
            continue
        files.append({"path": str(view_path.relative_to(root)), "fingerprint": _fingerprint(view_path)})
        parsed = _parse_view(view_path)
        view_name = view_path.name
        route_path = route.get("path", "")
        route_title = route.get("name", view_name)

        for event in parsed["events"]:
            calls = [call for call in parsed["api_calls"] if call["handler"] == event["handler"]]
            if not calls:
                continue
            for call in calls:
                api_info = api_functions.get(f"{call['module']}.{call['api_fn']}")
                if not api_info:
                    continue
                backend_key = f"{api_info['method']} {_normalize_api_path(_frontend_full_path(api_info['path']))}"
                backend_hit = backend_routes.get(backend_key)
                target_name = event["expr"].split("(")[0] or event["handler"]
                # 按钮文案优先取 handler 名（正则无法可靠取模板文案；人工在导入后校对）
                is_write = api_info["method"] in WRITE_METHODS or any(k in target_name for k in WRITE_KEYWORDS)
                candidates.append(
                    {
                        "name": f"{route_title} · {target_name}",
                        "page_route": route_path,
                        "api": {
                            "method": api_info["method"],
                            "path": api_info["path"],
                            "backend_match": backend_hit is not None,
                            "backend_line": backend_hit["line"] if backend_hit else None,
                        },
                        "source_refs": [
                            {"file": str(view_path.relative_to(root)), "line": event["line"], "kind": "event"},
                            {"file": str(view_path.relative_to(root)), "line": parsed["handlers"].get(event["handler"]), "kind": "handler"},
                            {"file": str(view_path.relative_to(root)), "line": call["line"], "kind": "api_call"},
                            {"file": api_info["file"], "line": api_info["line"], "kind": "api_def"},
                            *(
                                [{"file": backend_hit["file"], "line": backend_hit["line"], "kind": "backend_route"}]
                                if backend_hit
                                else []
                            ),
                        ],
                        "uncertainty": [
                            "按钮文案来自 handler 名推断，导入后需人工校对定位器",
                            "断言缺失：业务预期需人工补充后才能审核通过",
                        ],
                        "requires_review": is_write,
                        "suggested_steps": [
                            {"action": "navigate", "url": route_path},
                            {"action": "click", "target": {"type": "role", "role": "button", "name": target_name}},
                        ],
                        "imported_scenario_id": None,
                    }
                )

    if not candidates and not warnings:
        warnings.append("扫描完成但未发现可关联「页面事件 → API 调用」的候选路径（路由/视图/API 结构可能不匹配平台扫描口径）")

    return {"commit": commit, "files": files, "candidates": candidates, "warnings": warnings}
