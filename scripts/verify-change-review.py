"""Run the shipped UI and FastAPI together on loopback with a disposable DB."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time

repo = Path(__file__).resolve().parents[1]
dist = Path(os.getenv("ATP_BROWSER_TEST_DIST", repo / "frontend/dist")).resolve()
if not (dist / "index.html").is_file():
    raise SystemExit("Build frontend first, or set ATP_BROWSER_TEST_DIST to a fresh build.")
sys.path.insert(0, str(repo / "backend"))


def verify(root: Path):
    regression = sys.argv[1:] in (["--regression"],["--ci"])
    fixtures = sys.argv[1:] == ["--fixtures"]
    version_impact = sys.argv[1:] == ["--version-impact"]
    impact = sys.argv[1:] == ["--answer-impact"]
    examples = sys.argv[1:] == ["--examples"]
    assistant = sys.argv[1:] == ["--assistant"]
    advice = regression or sys.argv[1:] == ["--advice"]
    reuse = sys.argv[1:] == ["--reuse"]
    review_flow = sys.argv[1:] == ["--review-flow"]
    guided = sys.argv[1:] == ["--design"]
    delivery = sys.argv[1:] == ["--design-delivery"]
    design_lists = sys.argv[1:] == ["--design-lists"]
    prd_design = sys.argv[1:] == ["--prd-design"]
    design_documents = sys.argv[1:] == ["--design-documents"]
    review_input = sys.argv[1:] == ["--review-input"]
    preparation = sys.argv[1:] == ["--preparation"]
    # Override all app paths before importing app modules. No backend .env in cwd.
    os.chdir(root)
    os.environ.update(ATP_DATABASE_URL=f"sqlite:///{root/'isolated.db'}",
                      ATP_SECRET_KEY="plan103-browser-synthetic-fixture-only",
                      ATP_LLM_API_KEY="", ATP_LLM_BASE_URL="http://127.0.0.1:1",
                      ATP_BROWSER_TEST_DIST=str(dist), ATP_ALLOW_PRIVATE_NETWORKS="false",
                      ATP_ALLURE_RESULTS_DIR=str(root / "allure"), ATP_E2E_RUNS_ROOT=str(root / "runs"))
    import uvicorn
    from app.core.db import SessionLocal, init_db, engine
    from app.main import app
    from app.models import (ApiSpec, Document, Project, Requirement, TestCase, TestPoint,
                            E2ESourceScan, Execution, ReviewWorksheet)
    assert Path(engine.url.database).resolve() == root / "isolated.db"
    init_db()
    from app.casegen import exporter
    exporter.STORAGE_ROOT = (root / "exports").resolve()
    if prd_design:
        # Deterministic model replies. Every upload, queue, review and workbook uses the real app.
        from unittest.mock import patch
        from tests.test_e2e_flows import PRD, _fake_call, extractor, requirement_rules, functional, generator, llm_semantic
        for module in (extractor, requirement_rules, functional, generator, llm_semantic):
            patch.object(module, "call_structured", _fake_call).start()
        os.environ["ATP_TEST_PRD"] = PRD
    with SessionLocal() as db:
        if prd_design:
            # 只有预置了确定性模型回复的演练库才展示模型入口。默认演练仍为空配置。
            from app.ai.config_service import save_model_config
            save_model_config(db, {"api_key":"isolated-simulation-only", "model":"fixture"})
        if prd_design or design_documents:
            db.add_all([Project(id=i, name=f"隔离项目 {i}") for i in range(201, 212)])
        db.add_all([Project(id=101, name="合成演练 · 合同计费"), Project(id=102, name="第二个项目")])
        db.flush()
        for i, name in enumerate(["结算需求", "计费接口旧版", "计费接口新版"], 1):
            db.add(Document(id=i, name=name, doc_type="prd" if i == 1 else "openapi", content_hash=str(i),
                            project_id=101, raw="仅用于合成演练"))
        db.flush()
        db.add(Requirement(id=1, document_id=1, project_id=101, review_status="approved", title="查询结算余额"))
        db.add(Requirement(id=2, document_id=1, project_id=101, review_status="draft", title="新增加价规则"))
        for i, kind in enumerate(["string", "number"], 1):
            db.add(ApiSpec(id=i, document_id=i+1, spec_hash=str(i), operation_id="balance",
                           path="/credits", method="GET", response_schema={"properties": {"balance": {"type": kind}}}))
        db.flush()
        db.add(TestPoint(id=1, title="独立回查", project_id=101, requirement_id=1, review_status="approved", api_spec_id=2))
        db.add(E2ESourceScan(id=1, project_id=101, commit="abc1234", warnings=[], candidates=[{
            "source_refs": [{"file": "src/credits.ts", "line": 3}], "api": {"method": "get", "path": "/credits"}}]))
        db.flush()
        for i, name in enumerate(["结算余额等于明细合计", "旧版余额格式待审核", "人工核对预览"], 1):
            db.add(TestCase(id=i, test_point_id=1, project_id=101, requirement_id=1, name=name,
                            case_type="functional" if i == 3 else "api", status="draft" if i == 2 else "approved",
                            assertions=[{"type": "jsonpath", "path": "$.balance", "expect": 25}],
                            request={"method": "GET", "path": "/credits", "body": {"extra": "never-export-this"}}))
        # Same title, large IDs and more than a page of checks. No shared parent point.
        for i in range(2):
            rid = 123456780 + i
            db.add(Requirement(id=rid, document_id=1, project_id=101, review_status="approved", title="班次调整"))
            db.flush()
            db.add(TestPoint(id=10+i, title="核对排班", project_id=101, requirement_id=rid, review_status="approved"))
            db.flush()
            for n in range(6):
                db.add(TestCase(id=987654320 + 6*i + n, test_point_id=10+i, project_id=101, requirement_id=rid,
                                name="核对班次调整后的跨日工时", case_type="api", status="approved",
                                assertions=[{"type": "jsonpath", "path": "$.hours", "expect": 8}],
                                request={"method": "GET", "path": "/hours"}))
        if fixtures or review_input or review_flow:
            db.get(Project,101).name="游轮与人资 · 隔离演练"
        if reuse:
            db.get(Project,101).name="游轮订单 · 隔离演练"
            db.get(Requirement,1).title="改签补差价"
            db.get(Requirement,1).description="订单可进行改签（补差价不退款）"
            case=db.get(TestCase,3)
            case.name="改签补差后回查退款流水"
            case.expected_result="订单已改签并记录补差价，没有新增退款流水"
        if advice:
            from app.models import ExecutionResult
            db.get(Project,101).name="游轮期票 · 隔离演练"
            db.get(Document,1).name="订单需求摘录"
            req=db.get(Requirement,1)
            req.title="渠道期票兑换后自动核销"
            req.description=db.get(Document,1).raw="优化渠道期票退款流程，实现期票兑换后自动核销，杜绝未核销退款的资金风险。"
            for i,name in enumerate(["同票回查系统核销记录","核销回执字段兼容性","同一张期票重复兑换"],1):
                case=db.get(TestCase,i)
                case.name=name
                case.request={"method":"GET","path":"/redemptions","body":{"extra":"never-export-this"}}
                case.assertions=[{"type":"jsonpath","path":"$.redeemed","expect":True}]
                if i<3:
                    db.get(Document,i+1).name="模拟核销接口"+("旧版" if i==1 else "新版")
                    spec=db.get(ApiSpec,i)
                    spec.path="/redemptions"
                    spec.operation_id="redemption"
                    spec.response_schema={"properties":{"redeemed":{"type":"string" if i==1 else "boolean"}}}
            for eid,status in [(81,"failed"),(82,"passed"),(83,"failed")]:
                db.add(Execution(id=eid,project_id=102 if eid==83 else 101,status="completed",total=1,
                                 case_ids=[1],passed=int(status=="passed"),failed=int(status=="failed")))
                db.flush()
                db.add(ExecutionResult(execution_id=eid,case_id=1,status=status,error_message="never-export-history"))
        if regression:
            from verify_regression import seed
            seed(db)
        if preparation or advice:
            for rid in (123456780, 123456781):
                db.get(Requirement, rid).description = "班次定义包含上班时间、下班时间、允许迟到分钟数、允许早退分钟数、是否跨天、休息时长六项参数。"
        if assistant:
            # A newly submitted explicit requirement would otherwise sit behind several pages.
            db.add_all([Requirement(id=1100+i, document_id=1, project_id=101, review_status="needs_review",
                                   reasoning_type="unknown", title="核对计费口径", priority="P0")
                        for i in range(25)])
            # A mixed preview must commit just the eligible local example. The
            # second case has no verified target and must stay in needs_review.
            for n in (81, 82):
                db.add(TestCase(id=n, test_point_id=1, project_id=101, requirement_id=1,
                                status="needs_review", case_type="functional", name="同名核对样例",
                                review_reason="assistant_delivery",
                                meta={} if n == 81 else {"semantic_review": {"checks": []}}))
            db.add(TestCase(id=83, test_point_id=1, project_id=101, requirement_id=1,
                            status="rejected", case_type="functional", name="已驳回的风险假设",
                            review_reason="assistant_question", meta={"assistant_question":"假设涉及哪个渠道？"}))
            # Two names can match. The earlier point must still constrain the case query beyond 500.
            db.add_all([TestPoint(id=1000000000+i, title="核对排班", project_id=101,
                                  requirement_id=123456781, review_status="approved") for i in range(505)])
        if design_lists:
            db.add(Project(id=104, name="文件完整性演练"))
            db.flush()
            for cid, expected in ((401, "已释放名额"), (402, "逐" * 32767 + "失败时禁止重复扣款")):
                db.add(TestPoint(id=cid, project_id=104, title="配额复核", review_status="draft"))
                db.flush()
                db.add(TestCase(id=cid, project_id=104, test_point_id=cid, case_type="functional",
                                name=f"配额核对 {cid}", status="approved", expected_result=expected))
            db.add(Project(id=103, name="末页复核隔离项目"))
            db.flush()
            db.add(Document(id=103, project_id=103, name="本期核对清单", doc_type="text", content_hash="103", raw="仅用于合成演练"))
            db.flush()
            db.add_all([Requirement(id=n, project_id=103, document_id=103, title=f"排班需求 {n}",
                                    review_status="needs_review") for n in range(301, 322)])
            db.flush()
            db.add_all([TestPoint(id=n, project_id=103, requirement_id=n, title=f"排班测试点 {n}",
                                  review_status="needs_review") for n in range(301, 322)])
            db.flush()
            db.add_all([TestCase(id=n, project_id=103, requirement_id=n, test_point_id=n, name=f"排班用例 {n}",
                                 case_type="functional", status="needs_review") for n in range(301, 322)])
            # Existing downstream drafts must not lead past an unreviewed source.
            db.add(Document(id=4, project_id=102, name="核销规则", doc_type="text", content_hash="4", raw="仅用于合成演练"))
            db.flush()
            db.add(Requirement(id=4, project_id=102, document_id=4, review_status="needs_review", title="同一张票只核销一次"))
            db.flush()
            # 需求拆点使用 requirement。模型默认的 rule 是接口规则，不能提供回到需求的捷径。
            db.add(TestPoint(id=4, project_id=102, requirement_id=4, source="requirement", review_status="needs_review",
                             title="核对票号", extra={"semantic_review": {"checks": []}}))
            db.flush()
            db.add(TestCase(id=4, test_point_id=4, project_id=102, requirement_id=4, status="needs_review",
                            case_type="functional", name="核对重复回执", meta={"semantic_review": {"checks": []}}))
        db.commit()
    if fixtures:
        from app.api.fixtures import FixtureStart
        from app.api.preparation import PreparationCreate, PreparationPreview
        from app.fixtures import batches
        from app.requirement import preparation_store as store
        from app.models import FixtureBatch
        with SessionLocal() as db:
            d = store.preview(db, PreparationPreview(project_id=102, text="订单可进行改签（补差价不退款）"))
            item = store.create(db, PreparationCreate.model_validate({k:d[k] for k in (
                "title","sheet","text","mode","source_id","source_token","project_id")}))
            sample = batches.create(db,FixtureStart(project_id=102,preparation_id=item["id"],
                edit_token=item["edit_token"],request_id="a"*32))
            broken = db.get(FixtureBatch,sample["id"])
            broken.rows = [*broken.rows, {"id":"not-from-this-batch"}]
            db.commit()
    if assistant or impact or regression:
        from app.requirement.assistant import Delivery, deliver
        text = "入职申请提交成功后，系统自动通知审核人。"
        pack = Delivery.model_validate({"project": "隔离演示 · 通知", "stories": [{
            "title": "提交入职申请后通知审核人", "module": "入职审批",
            "intent": "作为审核人，我想及时知道有新申请。", "source": "演示说明 · 入职",
            "text": text, "quote": text, "rule_name": "提交后自动通知", "questions": ["是否需要失败重试？"],
            "preparation": "准备模拟通知通道。", "cleanup": "清理模拟通知。", "checks": "验证接收人及触发条件。",
            "cases": [{"name": "提交申请检查通知接收者", "kind":"positive", "precondition":"模拟审核人可用",
                       "data":"模拟审核人甲", "steps":["提交一份入职申请", "核对通知记录"], "expected":text}],
        }]})
        if impact or regression:
            from tests.test_assistant_delivery import PACK
            pack = Delivery.model_validate(PACK)
            if path := os.getenv("ATP_REVIEW_FIXTURE"):
                pack = Delivery.model_validate_json(Path(path).read_bytes())
            assert len(pack.stories) == 1
        result = deliver(engine, pack, write=True)
        os.environ["ATP_DELIVERY_PROJECT"] = str(result["project_id"])
        os.environ["ATP_DELIVERY_REQUIREMENT"] = str(result["requirements"][0])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(repo / "e2e-runner/.pw-browsers"))
            script = "verify-preparation.mjs" if preparation else "verify-change-review.mjs"
            if reuse or advice: script = "verify-reuse.mjs"
            if regression:
                script="verify-regression.mjs"
                os.environ["ATP_TEST_PYTHON"]=sys.executable
                os.environ["ATP_CI_MODE"]="1" if sys.argv[1:]==["--ci"] else "0"
            if review_flow: script = "verify-review-flow.mjs"
            if guided: script = "verify-design.mjs"
            if delivery:
                script = "verify-design-delivery.mjs"
                os.environ["ATP_DESIGN_DELIVERY_FIXTURE"] = str(port)
            if design_lists: script = "verify-design-lists.mjs"
            if prd_design: script = "verify-prd-design.mjs"
            if design_documents: script = "verify-design-documents.mjs"
            if review_input: script = "verify-review-input.mjs"
            if assistant: script = "verify-assistant.mjs"
            if fixtures: script = "verify-fixtures.mjs"
            if version_impact: script = "verify-version-impact.mjs"
            if impact: script = "verify-answer-impact.mjs"
            if examples: script = "verify-review-examples.mjs"
            subprocess.run(["node", str(repo / "e2e-runner/scripts" / script), str(port), *(["advice"] if advice else [])],
                           check=True, timeout=240)
            with SessionLocal() as db:
                assert db.query(Execution).count() == (3 if advice else 0)
                if assistant:
                    assert not db.query(ReviewWorksheet).count()
                    from app.models import Clarification
                    req = db.query(Requirement).filter_by(project_id=result["project_id"], review_status="needs_review").one()
                    assert req.meta["preparation"]["revision"] == 2
                    assert db.query(Clarification).filter_by(requirement_id=req.id).one().status == "open"
                    assert db.query(TestCase).filter_by(requirement_id=req.id).one().status == "needs_review"
                    assert db.get(TestCase, 81).status == "approved"
                    assert db.get(TestCase, 82).status == "needs_review"
                elif impact:
                    from app.models import Clarification, TestCaseVersion
                    rid = result["requirements"][0]
                    current = db.get(Requirement, rid)
                    assert current.review_status == "needs_review"
                    assert current.meta["preparation"]["revision"] == 4
                    assert current.meta["preparation"]["sheet"]["questions"][0]["answer"].startswith("待确认")
                    assert db.query(Clarification).filter_by(requirement_id=rid, status="resolved").count() == 1
                    case = db.query(TestCase).filter_by(requirement_id=rid, manual_edited=True).one()
                    assert case.version == 2 and case.status == "needs_review"
                    assert db.query(TestCaseVersion).filter_by(case_id=case.id).count() == 2
                elif fixtures:
                    rows = db.query(FixtureBatch).filter_by(project_id=101).order_by(FixtureBatch.id).all()
                    assert [b.recipe for b in rows] == ["partial_4","rebook","onboard","distributor","refund_rights"]
                    assert all(not b.rows and b.status == "cleaned" for b in rows)
                    assert db.get(FixtureBatch, sample["id"]).rows[-1]["id"]=="not-from-this-batch"
                    source = rows[0].preparation_id
                    db.rollback()
                    from verify_fixture_session import run
                    run(port,source)
                    assert not db.query(FixtureBatch).filter(FixtureBatch.project_id==101, FixtureBatch.status!="cleaned").count()
                    assert not db.query(ReviewWorksheet).count()
                elif version_impact:
                    versions = db.query(Requirement).filter_by(module_name="需求评审").order_by(Requirement.id).all()
                    assert [r.meta["preparation"]["revision"] for r in versions] == [1, 2, 1]
                    assert all(r.review_status == "needs_review" for r in versions)
                    assert {item["action"] for item in versions[1].meta["preparation"]["review_notes"][0]["items"]} == {
                        "keep", "edit", "add", "retire"}
                    assert "5分钟" in versions[0].description and "2分钟" in versions[1].description
                    assert not db.query(ReviewWorksheet).count()
                elif examples:
                    assert db.query(Requirement).filter(Requirement.module_name == "需求评审").count() == 0
                    assert db.query(ReviewWorksheet).count() == 0
                elif advice:
                    if regression:
                        from app.models import ReviewRecord
                        records=db.query(ReviewRecord).filter_by(target_type="ci_scope").all()
                        assert len(records)==(5 if os.environ["ATP_CI_MODE"]=="1" else 0)
                        assert all(r.target_id==101 and "redemptions" not in str(r.after) for r in records)
                    assert db.query(ReviewWorksheet).count()==0 and db.query(ExecutionResult).count()==3
                elif reuse:
                    saved=db.query(ReviewWorksheet).order_by(ReviewWorksheet.id).all()
                    assert len(saved)==2 and saved[-1].revision==5
                    assert saved[-1].items[1]["origin"]["edited"]
                elif prd_design:
                    from openpyxl import load_workbook
                    from app.models import ReviewRecord
                    for pid in (201, 202, 203):
                        assert db.query(Document).filter_by(project_id=pid).count() == 1
                        req=db.query(Requirement).filter_by(project_id=pid).one()
                        assert req.review_status=="approved" and req.locked
                        points=db.query(TestPoint).filter_by(project_id=pid, review_status="approved").all()
                        cases=db.query(TestCase).filter_by(project_id=pid).all()
                        assert len(points)==len(cases)==2 and all(p.locked for p in points)
                        assert all(c.status=="approved" and c.locked and c.requirement_id==req.id for c in cases)
                        assert {p.id for p in points}=={c.test_point_id for c in cases}
                        targets={"requirement":[req],"test_point":points,"test_case":cases}
                        for key, rows in targets.items():
                            for row in rows:
                                assert db.query(ReviewRecord).filter_by(target_type=key,target_id=row.id,action="approve").count()==1
                    workbooks=[]
                    for path in exporter.STORAGE_ROOT.glob("testcases_*.xlsx"):
                        book=load_workbook(path,read_only=True)
                        workbooks.append({r[0] for r in list(book.active.values)[1:]})
                        book.close()
                    # 可交付项为零时只读预览，不下载空工作簿。
                    assert len(workbooks)==5
                    for pid in (201,202,203):
                        assert {"TC-"+str(c.id) for c in db.query(TestCase).filter_by(project_id=pid)} in workbooks
                    multi=db.query(TestCase).filter_by(project_id=206).order_by(TestCase.id).all()
                    assert len(multi)==3
                    expected={"TC-"+str(c.id) for c in multi[1:]}
                    assert expected in workbooks and set() not in workbooks
                    assert any(len(rows)==1 and rows<expected for rows in workbooks)
                    assert not any("TC-"+str(multi[0].id) in rows for rows in workbooks)
                    assert not db.query(ReviewWorksheet).count()
                    print("工作簿逐条回读、锁定、审核记录与导出边界通过")
                elif design_documents:
                    assert not db.query(ReviewWorksheet).count()
                    assert db.query(Document).filter_by(project_id=201).count()==2
                    points=db.query(TestPoint).filter_by(project_id=201).all()
                    cases=db.query(TestCase).filter_by(project_id=201).all()
                    assert points and cases
                    assert all(row.review_status!="approved" and not row.locked for row in points)
                    assert all(row.status!="approved" and not row.locked for row in cases)
                    assert {c.test_point_id for c in cases}<={p.id for p in points}
                    assert {db.get(ApiSpec,p.api_spec_id).method.upper() for p in points}=={"GET"}
                elif design_lists:
                    assert not db.query(ReviewWorksheet).count()
                    assert not list(exporter.STORAGE_ROOT.glob("testcases_*.xlsx"))
                    assert db.get(TestPoint, 401).review_status == "draft"
                    assert db.get(TestCase, 402).expected_result.endswith("失败时禁止重复扣款")
                    for model in (Requirement, TestPoint, TestCase):
                        status = model.status if model is TestCase else model.review_status
                        assert db.query(model).filter(model.project_id==103, status=="approved").count()==1
                    assert db.query(TestCase).filter_by(project_id=103, name="已保存的排班修改").count()==1
                    assert db.get(TestPoint,310).deleted_at and db.get(TestCase,310).deleted_at
                    assert db.get(TestCase,310).name=="另一页修订的排班规则"
                    assert not db.query(TestCase).filter_by(name="还没保存的用例").count()
                    assert all(db.get(Document,i).deleted_at is None for i in (1,2,3))
                    assert db.get(Requirement,2).review_status=="draft"
                    assert db.get(TestPoint,1).deleted_at is None
                    assert db.get(TestCase,2).status=="draft"
                elif delivery:
                    rows = db.query(ReviewWorksheet).filter_by(project_id=102).all()
                    assert len(rows) == 2 and sorted(len(r.items) for r in rows) == [6, 50]
                    assert not any(r.events for r in rows)
                    cases = db.query(TestCase).filter_by(project_id=102).all()
                    assert len(cases) == 57 and sum(c.status == "needs_review" for c in cases) == 1
                    assert sorted(i["origin"]["id"] for r in rows for i in r.items) == sorted(
                        c.id for c in cases if c.status == "approved")
                elif guided:
                    req, conflict, retry = db.query(Requirement).filter_by(project_id=102).order_by(Requirement.id)
                    assert conflict.review_status == "needs_review" and not conflict.locked
                    assert not db.query(TestPoint).filter_by(requirement_id=conflict.id).first()
                    resumed = db.query(TestPoint).filter_by(requirement_id=retry.id).one()
                    assert resumed.review_status == "approved" and retry.locked and resumed.locked
                    assert not db.query(TestCase).filter_by(requirement_id=retry.id).first()
                    point = db.query(TestPoint).filter_by(requirement_id=req.id).one()
                    cases = db.query(TestCase).filter_by(project_id=102).all()
                    assert req.review_status == point.review_status == "approved" and req.locked and point.locked
                    assert len(cases) >= 2
                    for approved in cases:
                        assert approved.status == "approved" and approved.locked and approved.version == 1
                        assert approved.requirement_id == req.id and approved.test_point_id == point.id
                        assert "不计入次数" in point.expected_behavior == approved.expected_result
                    saved = db.query(ReviewWorksheet).one()
                    assert not saved.events and saved.project_id == 102
                    assert len(saved.items) == len(cases)
                    assert {item["origin"]["id"] for item in saved.items} == {case.id for case in cases}
                    assert all(not item["origin"]["edited"] for item in saved.items)
                elif review_flow:
                    from app.models import BusinessRule, TestCaseVersion
                    req = db.query(Requirement).filter_by(module_name="需求评审").one()
                    assert req.review_status == "approved" and req.locked
                    rule = db.query(BusinessRule).filter_by(requirement_id=req.id).one()
                    point = db.query(TestPoint).filter_by(requirement_id=req.id).one()
                    assert rule.description == point.expected_behavior and point.review_status == "approved" and point.locked
                    cases = db.query(TestCase).filter_by(requirement_id=req.id).all()
                    assert len(cases) == 5
                    assert sum(c.status == "needs_review" for c in cases) == 4
                    approved = next(c for c in cases if c.status == "approved")
                    assert approved.locked and "超出一间" in approved.name
                    from app.models import FixtureBatch
                    batch = db.query(FixtureBatch).one()
                    assert not batch.rows and batch.status == "cleaned" and batch.preparation_id == req.id
                    saved = db.query(ReviewWorksheet).one()
                    assert not saved.events and saved.items[-1]["origin"]["id"] == approved.id
                    for case in cases:
                        assert case.version == 1 and not case.quality_issues
                        if case.status == "needs_review":
                            assert case.review_reason == "preparation_local"
                        assert case.rule_refs[0]["rule_id"] == rule.id and case.test_point_id == point.id
                        assert db.query(TestCaseVersion).filter_by(case_id=case.id).one().change_source == "local"
                elif review_input:
                    drafts = db.query(Requirement).filter_by(module_name="需求评审").all()
                    assert drafts and all(r.project_id == 101 and r.review_status == "needs_review" for r in drafts)
                    assert not db.query(ReviewWorksheet).count()
                elif preparation:
                    saved = db.query(ReviewWorksheet).all()
                    assert len(saved) == 2 and all(r.revision == 1 for r in saved)
                else:
                    assert db.query(ReviewWorksheet).one().revision == 7
        finally:
            server.should_exit = True
            thread.join(10)
            engine.dispose()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="review-browser-") as scratch:
        verify(Path(scratch).resolve())
