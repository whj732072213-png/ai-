"""Run the platform's native Web UI suites on a new disposable instance only."""
import importlib.util, json, os, secrets, shutil, socket, sqlite3, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.request import urlopen

def require(ok, message):
    if not ok:
        raise RuntimeError(message)

def load_seed(name):
    spec = importlib.util.spec_from_file_location(name, root / "scripts" / (name+".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    require(mod.BASE == base, "unexpected target")
    return mod

def fixture():
    from app.core.db import SessionLocal,engine
    from app.models import Project,Document,Requirement,Clarification,TestPoint,TestCase,TestCaseVersion
    require(Path(engine.url.database).resolve()==dbfile,"refuse to seed a shared database")
    with SessionLocal() as session:
        p = Project(name="自检样本 · 入职申请")
        session.add(p)
        session.flush()
        doc = Document(name="入职申请.md",project_id=p.id,fmt="markdown",doc_type="requirement",content_hash="ui-fixture",raw="员工提交后主管审批")
        session.add(doc)
        session.flush()
        for i in range(3):
            req = Requirement(project_id=p.id,document_id=doc.id,review_status="needs_review",title=["主管审批","撤销申请","延后入职"][i])
            session.add(req)
            session.flush()
            if i==2:
                session.add(TestPoint(title="延期",project_id=p.id,requirement_id=req.id,review_status="needs_review"))
            if i==0:
                session.add(Clarification(requirement_id=req.id,question="审批是否允许撤回？"))
                tp=TestPoint(review_status="needs_review",title="提交申请",project_id=p.id,requirement_id=req.id)
                session.add(tp)
                session.flush()
                case=TestCase(name="主管批准申请",project_id=p.id,requirement_id=req.id,test_point_id=tp.id,
                                     case_type="functional",status="needs_review",steps=["审批"],expected_result="已批准")
                session.add(case)
                session.flush()
                session.add(TestCaseVersion(case_id=case.id,version=1,snapshot={"name":case.name,"steps":case.steps},reason="创建用例"))
        session.commit()

def save(name,value):
    (out/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8")

def run():
    p=load_seed("seed-platform-ui-acceptance")
    h=load_seed("seed-homepage-smoke-suite")
    fixture()
    status,report=p.req("POST","/api/quality/check",{"scope":"requirement","trigger":"manual"})
    require(status==200, str(report)[:180])
    pid=p.ensure_project()
    env_id=p.ensure_environment(pid)  # observation only
    status,env=p.req("POST","/api/e2e/environments",dict(name="隔离副本 · 按钮与工作台",code=h.ENV_CODE,
                      project_id=pid,base_url=base,allow_origins=[base],auth_mode="none",isolated=True,enabled=True))
    require(status==200 and env["isolated"] and env["base_url"]==base,"sandbox environment mismatch")
    save("platform-scenarios.json",p.SCENARIOS)
    ids=p.upsert_scenarios(pid)
    p.approve_scenarios(list(ids.values()))
    suites=p.upsert_suites(pid,ids)
    code,err=p.req("POST","/api/e2e/runs",dict(suite_id=list(suites.values())[1],environment_id=env_id,config={"headless":True},execution_mode="smoke"))
    require(code==400 and "isolated" in err["detail"],"active steps should be rejected outside of a sandbox")
    save("guard.json",{"status":code,"detail":err["detail"]})
    for index,(name,sid) in enumerate(suites.items()):
        res=p.run_suite(sid,env["id"] if index else env_id,"smoke")
        print(name,res,flush=True)
        save("platform-"+str(index)+".json",res)
    h.main()
    with sqlite3.connect(dbfile.as_uri()+"?mode=ro",uri=True) as db:
        db.row_factory=sqlite3.Row
        runs=[dict(it) for it in db.execute("select id,status,passed_count,failed_count,error_count,skipped_count from e2e_run order by id")]
        steps=[dict(it) for it in db.execute("""select s.run_id,c.code,s.phase,s.step_index,s.action,s.status,s.error_code,s.error_message,s.duration_ms
                      from e2e_step_result s join e2e_scenario c on s.scenario_id=c.id order by s.run_id,s.id""")]
    save("steps.json",steps)
    print("RESULT",runs,flush=True)
    save("result.json",runs)
    require(len(runs)==3 and [r["passed_count"] for r in runs]==[4,4,13] and all(r["status"]=="passed" for r in runs),"UI suite failed")
    planned=p.SCENARIOS+json.loads((out/"homepage/generated-scenarios.json").read_text())["scenarios"]
    require(len(planned)==21 and len({sc["code"] for sc in planned})==21,"scenario plan mismatch")
    require(all(s["status"]=="passed" for s in steps),"step failures or omissions")
    for index,sc in enumerate(planned):
        group=1 if index<4 else 2 if index<8 else 3
        rows=[s for s in steps if s["code"]==sc["code"] and s["run_id"]==group]
        actions=[(s["step_index"],s["action"]) for s in rows if s["step_index"]>=0]
        expected=list(enumerate(s["action"] for s in sc["steps"]))
        require(actions==expected and len(rows)==len(actions)+1,sc["code"]+" step sequence mismatch")
    total=sum(len(sc["steps"]) for sc in planned)
    require(len(steps)==total+21,"unexpected step count")
    print("PASS 21 native scenarios",total,"steps")

def launch():
    global dbfile,base
    with tempfile.TemporaryDirectory(prefix="atp-ui-") as work:
        temp=Path(work).resolve()
        dbfile=temp/"test.sqlite"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        require(port not in (8000,8100),"refuse fixed service ports")
        base=f"http://127.0.0.1:{port}"
        for k in list(os.environ):
            if k.startswith("ATP_"):
                del os.environ[k]
        os.environ.update(ATP_LLM_API_KEY="",ATP_LLM_BASE_URL="http://127.0.0.1:9/v1",ATP_LLM_EMBEDDING_MODEL="",
            ATP_SECRET_KEY=secrets.token_hex(32),ATP_DATABASE_URL=f"sqlite:///{dbfile}",ATP_E2E_RUNS_ROOT=str(out/"runs"),
            ATP_SMOKE_E2E_RUNS_ROOT=str(out/"runs"),ATP_ALLURE_RESULTS_DIR=str(temp/"allure"),ATP_ALLOW_PRIVATE_NETWORKS="false",
            ATP_SMOKE_RUN_CONFIG=json.dumps({"timeout_ms":10000}),ATP_BASE_URL=base,ATP_ACCEPTANCE_OUT=str(out),ATP_SMOKE_OUT=str(out/"homepage"),NO_PROXY="localhost,127.0.0.1",no_proxy="localhost,127.0.0.1",
            PLAYWRIGHT_BROWSERS_PATH=str(root/"e2e-runner/.pw-browsers"),ATP_BROWSER_TEST_DIST=str(temp/"dist"))
        shutil.copytree(dist,temp/"dist")
        token=secrets.token_hex(16)
        (temp/"dist"/"selfcheck.txt").write_text(token)
        sys.path.insert(0,str(root/"backend"))
        os.environ['PYTHONPATH']=str(root/"backend")
        os.chdir(temp)
        with (out/"service.log").open("wb") as log:
            proc=subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app","--host","127.0.0.1","--port",str(port)],stdout=log,stderr=log)
            try:
                for _ in range(240):
                    require(proc.poll() is None,"test instance stopped")
                    try:
                        with urlopen(base+"/selfcheck.txt",timeout=2) as r:
                            require(r.read()==token.encode() and dbfile.is_file(),"instance identity failed")
                        break
                    except OSError:
                        time.sleep(.25)
                else:
                    raise TimeoutError("test startup timed out")
                run()
            finally:
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=30)

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dist', type=Path, help="Already built Vue dist")
    parser.add_argument('--output', type=Path, required=True, help="New evidence directory")
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    dist=(args.dist or root/"frontend/dist").resolve()
    out=args.output.resolve()
    require((dist/"index.html").is_file() and (dist/"assets").is_dir(),"请先完成前端构建")
    require(not out.is_relative_to((root/"backend/storage").resolve()),"请使用独立证据目录")
    out.mkdir(parents=True,exist_ok=False,mode=0o700)
    launch()
