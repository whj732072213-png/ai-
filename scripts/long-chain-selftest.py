"""长业务链自测：在沙箱实例上构造 58 步链，连跑 N 次，记录耗时/通过率/失败分布。

用法（沙箱 8100 需已启动）：
  backend/.venv/bin/python scripts/long-chain-selftest.py [BASE] [RUNS]

安全边界：只写入沙箱实例（默认 127.0.0.1:8100）的测试环境/场景/链/执行记录，
不触碰生产 8000；不删除已有数据。
"""
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8100"
RUNS = int(sys.argv[2]) if len(sys.argv) > 2 else 5
TARGET = BASE  # 被测系统 = 沙箱平台自身（真实页面、真实接口）
OUT_DIR = Path("docs/test-reports/e2e/20261210-long-chain-selftest")
TERMINAL = {"passed", "failed", "error", "cancelled", "interrupted"}

# 本机自测不走系统代理（且规避 httpx 解析 NO_PROXY 中 [::1] 的问题）
client = httpx.Client(base_url=BASE, timeout=60.0, trust_env=False)


def api(method: str, path: str, **kwargs):
    resp = client.request(method, path, **kwargs)
    if resp.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {resp.status_code}: {resp.text[:400]}")
    return resp.json()


# 13 个页面：路径 + 稳定标记。工具条按钮在空/有数据两态下可能变化（如评测页），
# 数据状态敏感的页面改用静态标题文本断言，避免长链因环境数据变化而脆断。
PAGES = [
    ("/projects", {"type": "role", "role": "button", "name": "新建项目"}),
    ("/documents", {"type": "role", "role": "button", "name": "上传文档"}),
    ("/requirements", {"type": "role", "role": "button", "name": "刷新"}),
    ("/testpoints", {"type": "role", "role": "button", "name": "刷新"}),
    ("/testcases", {"type": "role", "role": "button", "name": "刷新"}),
    ("/executions", {"type": "role", "role": "button", "name": "开始执行"}),
    ("/quality", {"type": "role", "role": "button", "name": "执行质量检查"}),
    ("/evaluations", {"type": "text", "name": "评测任务"}),
    ("/e2e/environments", {"type": "role", "role": "button", "name": "新建测试环境"}),
    ("/e2e/scenarios", {"type": "role", "role": "button", "name": "新建测试场景"}),
    ("/e2e/suites", {"type": "role", "role": "button", "name": "新建业务链"}),
    ("/e2e/runs", {"type": "role", "role": "button", "name": "执行套件"}),
    ("/e2e/source", {"type": "role", "role": "button", "name": "刷新候选"}),
]


def page_steps(path: str, marker: dict) -> list[dict]:
    """每页 4 步：导航 → URL 断言 → 稳定标记可见断言 → 显式等待渲染完成。"""
    return [
        {"action": "navigate", "url": path},
        {"action": "assert_url", "expected": f"{TARGET}{path}"},
        {"action": "assert_visible", "target": marker},
        {"action": "wait_for", "target": marker, "state": "visible"},
    ]


def dashboard_steps() -> list[dict]:
    return [
        {"action": "navigate", "url": "/"},
        {"action": "assert_url", "expected": f"{TARGET}/"},
        {"action": "assert_text", "target": {"type": "text", "name": "工作台"}, "expected": "工作台"},
    ]


def ensure_environment() -> int:
    items = api("GET", "/api/e2e/environments", params={"page": 1, "size": 50})["items"]
    for item in items:
        if item["code"] == "longchain-target":
            return item["id"]
    env = api(
        "POST",
        "/api/e2e/environments",
        json={
            "name": "长链自测目标（沙箱平台自身）",
            "code": "longchain-target",
            "base_url": BASE,
            "allow_origins": [BASE],
            "enabled": True,
        },
    )
    return env["id"]


def create_scenario(name: str, code: str, steps: list[dict]) -> int:
    scenario = api(
        "POST",
        "/api/e2e/scenarios",
        json={"name": name, "code": code, "steps": steps, "cleanup_steps": [], "source": "manual"},
    )
    api("POST", f"/api/e2e/scenarios/{scenario['id']}/approve", json={"reason": "长链自测：只读导航链，断言完整"})
    return scenario["id"]


def ensure_suite(env_id: int, suffix: str) -> int:
    setup_id = create_scenario("长链自测-前置（进入工作台）", f"LC-SETUP-{suffix}", dashboard_steps())
    main1_id = create_scenario(
        "长链自测-主体1（前 7 页导航）",
        f"LC-MAIN1-{suffix}",
        [step for path, marker in PAGES[:7] for step in page_steps(path, marker)],
    )
    main2_id = create_scenario(
        "长链自测-主体2（后 6 页导航）",
        f"LC-MAIN2-{suffix}",
        [step for path, marker in PAGES[7:] for step in page_steps(path, marker)],
    )
    teardown_id = create_scenario("长链自测-清理（回到工作台）", f"LC-TEARDOWN-{suffix}", dashboard_steps())
    suite = api(
        "POST",
        "/api/e2e/suites",
        json={
            "name": f"长链自测-58步（{suffix}）",
            "description": "自测：13 页 × 4 步 + 前置/清理，只读导航长链",
            "project_id": None,
            "setup_refs": [{"scenario_id": setup_id, "version": 1}],
            "scenario_refs": [{"scenario_id": main1_id, "version": 1}, {"scenario_id": main2_id, "version": 1}],
            "teardown_refs": [{"scenario_id": teardown_id, "version": 1}],
            "config": {"continue_on_failure": True},
            "enabled": True,
        },
    )
    return suite["id"]


def run_once(suite_id: int, env_id: int, index: int) -> dict:
    started = time.monotonic()
    created = api("POST", "/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id, "config": {"headless": True}})
    run_id = created["run_id"]
    detail = None
    while time.monotonic() - started < 300:
        detail = api("GET", f"/api/e2e/runs/{run_id}")
        if detail["status"] in TERMINAL:
            break
        time.sleep(1.0)
    wall = round(time.monotonic() - started, 2)
    steps = api("GET", f"/api/e2e/runs/{run_id}/steps")["items"]
    scenario_rows = [s for s in steps if s["action"] == "scenario:result"]
    cleanup_rows = [s for s in steps if s["action"] == "cleanup:result"]
    return {
        "index": index,
        "run_id": run_id,
        "status": detail["status"],
        "wall_seconds": wall,
        "duration_ms": detail.get("duration_ms"),
        "total": detail.get("total_count"),
        "passed": detail.get("passed_count"),
        "failed": detail.get("failed_count"),
        "error": detail.get("error_count"),
        "skipped": detail.get("skipped_count"),
        "completed": detail.get("completed"),
        "step_rows": len([s for s in steps if s["step_index"] >= 0]),
        "scenario_rows": len(scenario_rows),
        "cleanup_result": cleanup_rows[0]["status"] if cleanup_rows else None,
        "residue": detail.get("residue"),
        "error_summary": detail.get("error_summary") or "",
    }


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    suffix = datetime.now().strftime("%H%M%S")
    env_id = ensure_environment()
    suite_id = ensure_suite(env_id, suffix)
    print(f"环境 #{env_id} · 长链套件 #{suite_id} · 计划执行 {RUNS} 次")
    results = []
    for index in range(1, RUNS + 1):
        result = run_once(suite_id, env_id, index)
        results.append(result)
        print(
            f"run {index}: {result['status']} · {result['duration_ms']}ms · "
            f"通过 {result['passed']}/{result['total']} · 失败 {result['failed']} · 异常 {result['error']} · "
            f"步骤行 {result['step_rows']} · 清理 {result['cleanup_result']}"
        )
    passed_runs = sum(1 for r in results if r["status"] == "passed")
    summary = {
        "base": BASE,
        "suffix": suffix,
        "environment_id": env_id,
        "suite_id": suite_id,
        "runs_requested": RUNS,
        "runs_passed": passed_runs,
        "pass_rate": round(passed_runs / RUNS, 4),
        "duration_ms_list": [r["duration_ms"] for r in results],
        "duration_ms_avg": round(sum(r["duration_ms"] or 0 for r in results) / RUNS),
        "duration_ms_min": min(r["duration_ms"] or 0 for r in results),
        "duration_ms_max": max(r["duration_ms"] or 0 for r in results),
        "step_rows": results[0]["step_rows"] if results else 0,
        "fail_detail": [r for r in results if r["status"] != "passed"],
        "results": results,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    (OUT_DIR / "results.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n汇总：{passed_runs}/{RUNS} 通过 · 平均 {summary['duration_ms_avg']}ms · "
          f"范围 {summary['duration_ms_min']}–{summary['duration_ms_max']}ms · 结果已写入 {OUT_DIR}/results.json")


if __name__ == "__main__":
    main()
