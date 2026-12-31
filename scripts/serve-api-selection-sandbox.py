"""Disposable loopback API fixture for real-browser selection acceptance."""
import argparse
import json
import os
from pathlib import Path
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
assert ROOT != Path('/Users/wanghongjian/Documents/autotest-platform')
assert not (ROOT/'backend/.env').exists(), 'Only use a credential-free checkout'
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--runtime',type=Path,required=True)
parser.add_argument('--port',type=int,default=8147)
args=parser.parse_args()
runtime=args.runtime.resolve(); runtime.mkdir(parents=True,exist_ok=True)
assert str(runtime).startswith(('/tmp/','/private/tmp/')) and not (runtime/'api.db').exists()
for key in list(os.environ):
    if key.startswith('ATP_'): del os.environ[key]
os.environ.update(ATP_DATABASE_URL=f'sqlite:///{runtime}/api.db', ATP_ALLURE_RESULTS_DIR=str(runtime/'allure'),
                  ATP_E2E_RUNS_ROOT=str(runtime/'web'), ATP_SECRET_KEY='synthetic-selection-only')
os.chdir(ROOT/'backend'); sys.path.insert(0,str(ROOT/'backend'))
received=[]
class Target(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        received.append(self.path)
        body=json.dumps({'ok':True,'path':self.path}).encode()
        self.send_response(200); self.send_header('Content-Type','application/json')
        self.end_headers(); self.wfile.write(body)
target=ThreadingHTTPServer(('127.0.0.1',0),Target)
threading.Thread(target=target.serve_forever,daemon=True).start()
from app.core.db import init_db,SessionLocal
from app.models import Project,TestPoint,TestCase,Environment
init_db()
with SessionLocal() as db:
    a,b=Project(name='浏览器合成甲'),Project(name='浏览器合成乙')
    point=TestPoint(title='浏览器合成接口点')
    db.add_all([a,b,point]); db.flush()
    env=Environment(name='乙项目隔离目标',project_id=b.id,base_url=f'http://127.0.0.1:{target.server_port}',allow_hosts=['127.0.0.1'],timeout=2)
    db.add(env); db.flush()
    ids={}
    for name,project,status,kind,expect in [
        *[(f'边界样本{i}',b.id,'approved','api',200) for i in range(200)],
        ('未选接口',b.id,'approved','api',200),('草稿接口',b.id,'draft','api',200),
        ('功能样本',b.id,'approved','functional',200),('其他项目接口',a.id,'approved','api',200),
        ('未归属接口样本',None,'approved','api',200),
        ('接口乙断言失败',b.id,'approved','api',201),('接口甲成功',b.id,'approved','api',200)]:
        case=TestCase(test_point_id=point.id,name=name,project_id=project,status=status,case_type=kind,level='P1',
            request={'method':'GET','path':f'/synthetic/{len(ids)+1}'},assertions=[{'type':'status_code','expect':expect}])
        db.add(case); db.flush(); ids[name]=case.id
    db.add(Environment(name='未归属隔离目标',project_id=None,base_url=env.base_url,allow_hosts=['127.0.0.1'],timeout=2))
    db.commit(); fixture={'identity':'api-selection-synthetic-v1','project':b.id,'other_project':a.id,'environment':env.id,'cases':ids,'runtime':str(runtime)}
from app.main import app
@app.get('/__selection_fixture')
def identity(): return {**fixture,'received':list(received)}
@app.post('/__selection_change/{case_id}')
def change(case_id:int):
    assert case_id in ids.values()
    with SessionLocal() as db:
        row=db.get(TestCase,case_id); row.version+=1; db.commit()
    return {'changed':case_id}
app.router.routes[0:0]=app.router.routes[-2:]; del app.router.routes[-2:]
(runtime/'fixture.json').write_text(json.dumps(fixture,ensure_ascii=False))
import uvicorn
try: uvicorn.run(app,host='127.0.0.1',port=args.port)
finally: target.shutdown()
