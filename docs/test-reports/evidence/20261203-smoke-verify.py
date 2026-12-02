"""核心链路可信度升级 · 真实实例端到端冒烟（隔离端口 8011 + 生产库副本，不写生产库）。

覆盖：老逻辑回归（列表/质量检查/接口链生成）+ 新能力冒烟
（trace 字段 / evidence_support / business_error_codes / coverage_plan / LLM 降级）。
"""
import io
import sqlite3
import sys

import httpx
from docx import Document as DocxDocument

BASE = "http://127.0.0.1:8011"
FAILURES: list[str] = []


def check(label: str, cond: bool, extra: str = "") -> None:
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {label} {extra}")
    if not cond:
        FAILURES.append(label)


def main() -> int:
    # trust_env=False：本机直连，且规避本机 NO_PROXY 含 [::1] 触发旧版 httpx 解析缺陷
    client = httpx.Client(base_url=BASE, timeout=300, trust_env=False)

    # 0. 健康检查
    health = client.get("/health")
    check("health", health.status_code == 200, str(health.status_code))

    # 1. 既有生产数据回归
    projects = client.get("/api/projects")
    check("projects list", projects.status_code == 200, str(projects.status_code))
    project_list = projects.json().get("items") or []
    pid = next((item["id"] for item in project_list if item.get("name")), None)
    check("has project", pid is not None, f"project_id={pid}")

    requirements = client.get("/api/requirements", params={"project_id": pid, "page": 1, "size": 200})
    req_ok = requirements.status_code == 200 and requirements.json()["total"] > 0
    check("requirements list (old data)", req_ok, str(requirements.status_code))
    first_req = (requirements.json().get("items") or [{}])[0]
    check("A1 trace key present on legacy rows", "trace" in first_req, f"trace={first_req.get('trace')}")

    # 待复核需求生成测试点 → 400 是正确业务门禁（老逻辑回归）
    blocked_candidate = next(
        (item for item in requirements.json()["items"] if item.get("review_status") == "needs_review"),
        None,
    )
    if blocked_candidate:
        blocked = client.post(
            f"/api/requirements/{blocked_candidate['id']}/testpoints/generate",
            json={"dry_run": False, "wait": True},
        )
        check("needs_review requirement blocked (400)", blocked.status_code == 400, blocked.text[:80])

    rid_with_rules = None
    for item in requirements.json()["items"]:
        if item.get("review_status") not in ("draft", "approved") or item.get("stale"):
            continue
        detail = client.get(f"/api/requirements/{item['id']}")
        if detail.status_code == 200 and detail.json()["rules"]:
            rid_with_rules = item["id"]
            break
    check("found draft requirement with rules", rid_with_rules is not None, f"rid={rid_with_rules}")

    quality = client.post(
        "/api/quality/check",
        json={"project_id": pid, "scope": "requirement", "trigger": "manual"},
    )
    check("quality check (old data)", quality.status_code == 200, str(quality.status_code))
    q_body = quality.json()
    support = (q_body.get("sections") or {}).get("evidence_support")
    check("A3 evidence_support section present", support is not None and "rules_total" in support)
    req_section = (q_body.get("sections") or {}).get("requirement") or {}
    check(
        "A3 does not pollute total_count",
        q_body.get("total_count") == req_section.get("total"),
        f"total_count={q_body.get('total_count')} req_total={req_section.get('total')}",
    )

    cases = client.get("/api/testcases", params={"project_id": pid, "case_type": "functional", "page": 1, "size": 5})
    check("testcases list (old data)", cases.status_code == 200, str(cases.status_code))
    points = client.get("/api/testpoints", params={"project_id": pid, "page": 1, "size": 5})
    check("testpoints list (old data)", points.status_code == 200, str(points.status_code))

    # 2. B2：需求测试点生成（LLM 不可用 → 优雅降级 + coverage_plan）
    if rid_with_rules:
        generated = client.post(
            f"/api/requirements/{rid_with_rules}/testpoints/generate",
            json={"dry_run": False, "wait": True},
        )
        check("requirement testpoints generate", generated.status_code == 200, str(generated.status_code))
        stats = generated.json().get("stats") or {}
        check("B2 coverage_plan present", "coverage_plan" in stats, f"plan={stats.get('coverage_plan')}")
        llm_status = (stats.get("llm") or {}).get("status")
        # 有 Key 时真实调用（ok）；无 Key 时必须优雅降级（unavailable）——两条都算通过
        check(
            "LLM path healthy (ok or graceful unavailable)",
            llm_status in ("ok", "unavailable"),
            f"llm={stats.get('llm')}",
        )

    # 3. 新项目 OpenAPI 接口链（老逻辑回归）
    import time as _time

    smoke_name = f"冒烟验证-{int(_time.time())}"
    created = client.post("/api/projects", json={"name": smoke_name, "description": "smoke"})
    check("create project", created.status_code == 200, str(created.status_code))
    pid2 = created.json()["id"]
    with open("tests/fixtures/sample_openapi.yaml", "rb") as handle:
        uploaded = client.post(
            "/api/documents/upload",
            files={"file": ("sample.yaml", handle.read(), "application/yaml")},
            data={"project_id": str(pid2)},
        )
    check("openapi upload", uploaded.status_code == 200, str(uploaded.status_code))
    doc_id = uploaded.json()["document_id"]

    gen_points = client.post(
        f"/api/documents/{doc_id}/points",
        json={"use_llm": False, "use_schemathesis": False, "dry_run": False, "wait": True},
    )
    check("api points generate (rules)", gen_points.status_code == 200, str(gen_points.status_code))
    check("api points non-empty", (gen_points.json().get("total") or 0) > 0, f"total={gen_points.json().get('total')}")

    gen_cases = client.post(
        f"/api/documents/{doc_id}/cases",
        json={"use_llm": False, "dry_run": False, "wait": True},
    )
    check("api cases generate", gen_cases.status_code == 200, str(gen_cases.status_code))
    case_stats = gen_cases.json()
    check("api cases non-empty", (case_stats.get("to_insert") or 0) > 0, f"to_insert={case_stats.get('to_insert')}")

    # 4. C1：Word 接口文档（含错误码表）→ 结构化 + 业务码断言点
    docx_bytes = _build_docx_with_error_codes()
    docx_uploaded = client.post(
        "/api/documents/upload",
        files={"file": ("api-smoke.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        data={"project_id": str(pid2), "doc_type_hint": "api"},
    )
    check("docx interface upload", docx_uploaded.status_code == 200, str(docx_uploaded.status_code))
    docx_id = docx_uploaded.json()["document_id"]
    docx_points = client.post(
        f"/api/documents/{docx_id}/points",
        json={"use_llm": False, "use_schemathesis": False, "dry_run": False, "wait": True},
    )
    check("docx points generate", docx_points.status_code == 200, str(docx_points.status_code))

    # 数据库侧核验：业务错误码结构化 + 业务错误码断言点
    connection = sqlite3.connect("/tmp/verify-20261203.db")
    spec_rows = connection.execute(
        "SELECT security FROM api_spec WHERE document_id = (SELECT id FROM document WHERE name='api-smoke.docx') LIMIT 1"
    ).fetchall()
    business_count = connection.execute(
        "SELECT COUNT(*) FROM test_point WHERE category='business_error' AND api_spec_id IN "
        "(SELECT id FROM api_spec WHERE document_id=(SELECT id FROM document WHERE name='api-smoke.docx'))"
    ).fetchone()[0]
    connection.close()
    structured = spec_rows and "business_error_codes" in (spec_rows[0][0] or "{}")
    check("C1 business_error_codes structured in spec", structured, str((spec_rows or [("",)])[0][0][:120] if spec_rows else "no spec"))
    check("C1 business error points generated", business_count >= 2, f"count={business_count}")

    # 5. 清理冒烟项目（副本库，不影响生产）
    deleted = client.delete(f"/api/projects/{pid2}", params={"confirm": "true"})
    check("cleanup smoke project", deleted.status_code == 200, str(deleted.status_code))

    print()
    if FAILURES:
        print(f"SMOKE FAILED: {len(FAILURES)} failure(s): {FAILURES}")
        return 1
    print("SMOKE PASSED: all checks green")
    return 0


def _build_docx_with_error_codes() -> bytes:
    document = DocxDocument()
    document.add_heading("支付接口文档", level=1)

    def add_table(headers, rows):
        table = document.add_table(rows=1, cols=len(headers))
        for index, header in enumerate(headers):
            table.rows[0].cells[index].text = header
        for row in rows:
            cells = table.add_row().cells
            for index, value in enumerate(row):
                cells[index].text = str(value)

    document.add_heading("5.1 下单", level=3)
    document.add_paragraph("请求方式：POST　　请求路径：/v1/pay/create　　鉴权：是　　幂等：是　　限流：100 QPS")
    add_table(["字段", "类型", "必填", "说明"], [["amount", "Decimal", "是", "金额"], ["orderNo", "String", "是", "订单号"]])
    document.add_heading("5.2 查询订单", level=3)
    document.add_paragraph("请求方式：GET　　请求路径：/v1/pay/query　　鉴权：是　　幂等：是　　限流：100 QPS")
    add_table(["字段", "类型", "必填", "说明"], [["orderNo", "String", "是", "订单号"]])
    document.add_heading("错误码", level=3)
    add_table(
        ["错误码", "说明"],
        [["PAY_1001", "余额不足"], ["PAY_1002", "重复提交"], ["SYS_1001", "参数校验失败"]],
    )
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


if __name__ == "__main__":
    sys.exit(main())
