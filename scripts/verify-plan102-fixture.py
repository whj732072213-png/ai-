import json,os,threading,socket,sys,tempfile
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
# Never import app configuration until paths and secrets are isolated.
if len(sys.argv) != 2:
    raise SystemExit("Usage: verify-plan102-fixture.py NEW_EMPTY_TEMP_DIRECTORY")
root=Path(sys.argv[1]).resolve()
if (Path(__file__).resolve().parents[1]/"backend"/".env").exists():
    raise SystemExit("Use a clean isolated checkout without a real .env")
if root.exists() and any(root.iterdir()):
    raise SystemExit("Refusing a nonempty verification directory")
if root == Path(tempfile.gettempdir()).resolve() or not root.is_relative_to(Path(tempfile.gettempdir()).resolve()):
    raise SystemExit("Verification directory must be under system temp")
root.mkdir(parents=True, exist_ok=True)
os.environ.update(ATP_DATABASE_URL=f"sqlite:///{root/'browser.db'}", ATP_SECRET_KEY="synthetic-plan102-verification-key", ATP_LLM_API_KEY="", ATP_ALLOW_PRIVATE_NETWORKS="true", ATP_ALLURE_RESULTS_DIR=str(root/'allure'), ATP_E2E_RUNS_ROOT=str(root/'runs'))
from app.core.db import init_db,SessionLocal
from app.core.config import settings
from app.models import Project,Document,DocumentVersion,Requirement,BusinessRule,Evidence,TestPoint,TestCase,Execution,ExecutionResult,Environment
from app.requirement.semantic_review import classify_clauses,digest
from app.runner import service
import uvicorn

calls=0
class Stub(BaseHTTPRequestHandler):
    def do_GET(self):
        global calls
        if self.path=="/count": body={"count":calls}
        else:
            calls+=1
            body={"accepted":True} if self.path=="/receipt" else {"paid":1} if self.path=="/amount" else {"nil":None, "text":"0"} if self.path=="/missing" else {"ticket_no":"SYNTH_TICKET_ACTUAL_1dc3"}
            if self.path == "/ticket":
                body.update(tickets=[{"id":"SYNTH_TICKET_ROW_1","verified":False},
                                     {"id":"SYNTH_TICKET_ROW_2","verified":True}],
                            copy="SYNTH_TICKET_ROW_2",
                            mappings={"SYNTH_TICKET_OLD":"SYNTH_TICKET_NEW"})
        data=json.dumps(body).encode()
        self.send_response(200);self.send_header("Content-Type","application/json");self.end_headers();self.wfile.write(data)
    def log_message(self,*args): pass
stub=ThreadingHTTPServer(("127.0.0.1",0),Stub)
threading.Thread(target=stub.serve_forever,daemon=True).start()
base=f"http://127.0.0.1:{stub.server_port}"
settings.assertion_diagnostics_safe_fields=[{"base_url":base,"method":"GET","path_template":path,"path":"$.paid","label":"退款金额","unit":"fen","type":"integer"} for path in ("/amount","/missing")]
settings.assertion_diagnostics_safe_fields.extend(
    dict(settings.assertion_diagnostics_safe_fields[-1], path="$."+field, label=label)
    for field,label in (("nil","空值示例"),("text","类型示例")))
init_db()
with SessionLocal() as db:
    p=Project(name="方案102隔离验收")
    db.add(p);db.flush()
    source="后续每小时自动同步一次"
    d=Document(name="合成需求",raw=source,fmt="md",doc_type="prd",project_id=p.id,content_hash="syn102-req")
    db.add(d);db.flush()
    v=DocumentVersion(document_id=d.id,version=1,content_hash="syn102-req-v1",raw=source)
    db.add(v);db.flush()
    req=Requirement(document_id=d.id,document_version_id=v.id,project_id=p.id,title="合成同步需求",description=source,
                    reasoning_type="explicit",fingerprint="syn102-req")
    db.add(req);db.flush()
    rule=BusinessRule(requirement_id=req.id,project_id=p.id,name="同步周期规则",description=source,is_explicit=True,
                     needs_confirmation=False,analysis_revision=1,reasoning_type="explicit",fingerprint="syn102-rule")
    db.add(rule);db.flush()
    er=Evidence(project_id=p.id,document_id=d.id,document_version_id=v.id,target_type="requirement",target_id=req.id,quote=source,section="目标")
    eb=Evidence(project_id=p.id,document_id=d.id,document_version_id=v.id,target_type="business_rule",target_id=rule.id,quote=source,section="目标")
    db.add_all([er,eb]);db.flush()
    req.meta={"semantic_review":{"policy_version":1,"document_version_id":v.id,"source_classifications":[
        {"evidence_id":e.id,"target_type":e.target_type,"target_id":e.target_id,"section":e.section,
         "clauses":classify_clauses(e.quote),"document_version_id":v.id} for e in (er,eb)]}}
    wrong="后续每天自动同步一次"
    point=TestPoint(project_id=p.id,requirement_id=req.id,title="隔离语义测试点",description="校准周期",
        expected_behavior=wrong,source="llm",reasoning_type="inferred",review_status="needs_review",
        rule_refs=[{"rule_id":rule.id,"name":rule.name,"explicit":True}],
        fingerprint="syn102-point",extra={"semantic_review":{"policy_version":1,"expected_digest":digest(wrong),
          "checks":[{"rule_id":rule.id,"eligible":False,"verdict":"conflict","findings":[{"code":"PERIOD_MISMATCH","reason":"周期不一致"}]}]}})
    db.add(point);db.flush()
    api=TestPoint(project_id=p.id,title="隔离接口点",source="rule",review_status="approved",locked=True,fingerprint="syn102-api")
    db.add(api);db.flush()
    specs=[("/amount",1)]*50 + [("/amount",0),("/missing",0),("/ticket","SYNTH_TICKET_EXPECTED_8ea1")]
    cases=[]
    for index,(path,expected) in enumerate(specs,1):
        assertion={"type":"jsonpath","path":"$.ticket_no" if path=="/ticket" else "$.paid","expect":expected}
        assertions=[assertion]
        if path=="/missing":
            assertions.extend([{"type":"jsonpath","path":"$."+field,"expect":0} for field in ("nil","text")])
            assertions.append({"type":"status_not_in","expect":[200,409]})
        c=TestCase(test_point_id=api.id,project_id=p.id,name=f"隔离接口步骤 {index}",case_type="api",
                   status="approved",request={"method":"GET","path":path,"path_template":path},assertions=assertions,
                   fingerprint=f"syn102-api-{index}")
        db.add(c);db.flush();cases.append(c)
    env = Environment(project_id=p.id, name="隔离只读", base_url=base, allow_hosts=["127.0.0.1"], timeout=5)
    db.add(env)
    db.commit()
    # An independent batch continues after failure. A chain must stop at 51.
    selection = dict(environment_id=env.id, case_ids=[c.id for c in cases])
    preview = service.preview_execution(db, **selection)
    run = service.run_execution(db, expected_selection_digest=preview["selection_digest"], **selection)
    execution = db.get(Execution, run["execution_id"], populate_existing=True)
    assert (execution.status, execution.passed, execution.failed, calls) == ("completed", 50, 3, 53), (
        execution.status, execution.passed, execution.failed, calls, execution.error_summary)
    results = db.query(ExecutionResult).filter_by(execution_id=execution.id).order_by(ExecutionResult.id).all()
    for step, (case, result) in enumerate(zip(cases, results, strict=True), 1):
        assert case.id == result.case_id and result.status == ("passed" if step<=50 else "failed")
        assert "SYNTH_TICKET" not in json.dumps([result.request_snapshot, result.response_snapshot, result.error_message])
        if step == 53:
            assert result.response_snapshot["body"]["tickets"] == [
                {"id":"***","verified":False},{"id":"***","verified":True}]
        if step>=51:
            diagnostic = result.response_snapshot["assertion_diagnostics_v1"]
            assert diagnostic["step"] == step
            if step == 51:
                assert diagnostic["items"][0]["delta"] == 1
            case.assertions=[{"type":"jsonpath","path":"$.paid","expect":99}]
    for attachment in (root/"allure").rglob("*"):
        if attachment.is_file():
            assert b"SYNTH_TICKET" not in attachment.read_bytes(), attachment.name
    db.commit()
    # A receipt is a successful HTTP assertion without proof of the business result.
    receipt = TestCase(test_point_id=api.id, project_id=p.id, name="兑换仅受理", case_type="api", status="approved",
                       request={"method":"GET","path":"/receipt"},
                       assertions=[{"type":"jsonpath","path":"$.accepted","expect":True}],fingerprint="syn102-receipt")
    db.add(receipt)
    db.commit()
    weak = dict(environment_id=env.id, case_ids=[receipt.id])
    preview = service.preview_execution(db, **weak, include_diagnostics=True)
    assert "受理" in preview["cases"][0]["outcome_warning"]
    recorded = service.run_execution(db, expected_selection_digest=preview["selection_digest"], **weak)
    assert recorded["passed"] == 1 and calls == 54
    # A later edit must not remove the saved warning.
    receipt.assertions = [{"type":"jsonpath","path":"$.verified","expect":True}]
    receipt.version = 2
    db.commit()
    old=Execution(project_id=p.id, environment_id=env.id, name="历史合成记录", status="completed",
                  total=1, passed=0, failed=1, case_ids=[cases[-1].id])
    db.add(old); db.flush()
    db.add(ExecutionResult(execution_id=old.id, case_id=cases[-1].id, status="failed", error_message="历史断言失败"))
    db.commit()
    ids={"weak":recorded["execution_id"],"execution":execution.id,"old":old.id,"point":point.id,"req":req.id,"project":p.id,"stub":stub.server_port,"count":calls}
port=18902
with socket.socket() as s:
    s.bind(("127.0.0.1",0));port=s.getsockname()[1]
ids["port"]=port
(root/"browser-fixture.json").write_text(json.dumps(ids))
uvicorn.run("app.main:app",host="127.0.0.1",port=port,log_level="warning")
