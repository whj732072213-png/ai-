"""Real HTTP/pytest input-contract regression; creates and retains a fresh sandbox.

Run from an isolated checkout with no backend/.env. No production services,
credentials, LLMs or databases are used. Targets are fixed loopback ports.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
assert ROOT != Path('/Users/wanghongjian/Documents/autotest-platform')
assert not (ROOT / 'backend/.env').exists(), 'Use a credential-free checkout'
BASE = 'http://127.0.0.1:8137'
TARGET = 'http://127.0.0.1:8138'
IDENTITY = 'autotest-phase3-api-synthetic-v1'


def serve():
    runtime = Path(os.environ['PHASE3_API_RUNTIME']).resolve()
    assert str(runtime).startswith('/private/tmp/') or str(runtime).startswith('/tmp/')
    assert not (runtime / 'api.db').exists(), 'Never reuse or clear an existing database'
    for key in list(os.environ):
        if key.startswith('ATP_'):
            del os.environ[key]
    os.environ.update(ATP_DATABASE_URL=f'sqlite:///{runtime}/api.db',
                      ATP_ALLURE_RESULTS_DIR=str(runtime / 'allure'),
                      ATP_E2E_RUNS_ROOT=str(runtime / 'web-runs'),
                      ATP_SECRET_KEY='synthetic-phase3-runtime-key')
    os.chdir(ROOT / 'backend')
    sys.path.insert(0, str(ROOT / 'backend'))
    from app.core.db import init_db, SessionLocal
    from app.models import Project, TestPoint, TestCase, Environment
    init_db()
    with SessionLocal() as db:
        a, b = Project(name='合成API项目A'), Project(name='合成API项目B')
        point = TestPoint(title='合成API测试点')
        db.add_all([a, b, point]); db.flush()
        env = Environment(name='合成API环境A', project_id=a.id, base_url=TARGET,
                          static_token='synthetic-runtime-token', allow_hosts=['127.0.0.1'], timeout=30)
        db.add(env); db.flush()
        cases = {}
        for name, project, level, status, stale in [
            ('a-normal', a.id, 'P2', 'approved', False),
            ('b-normal', b.id, 'P2', 'approved', False),
            ('unassigned', None, 'P2', 'approved', False),
            ('a-draft', a.id, 'P2', 'draft', False),
            ('a-stale', a.id, 'P2', 'approved', True),
            ('slow', a.id, 'P0', 'approved', False),
            ('second', a.id, 'P1', 'approved', False),
        ]:
            case = TestCase(test_point_id=point.id, name=name, project_id=project,
                            level=level, status=status, stale=stale, case_type='api',
                            request={'method': 'GET', 'path': '/' + name},
                            assertions=[{'type': 'status_code', 'expect': 200}])
            db.add(case); db.flush(); cases[name] = case.id
        db.commit()
        fixture = {'fixture': IDENTITY, 'synthetic': True, 'project': a.id,
                   'other_project': b.id, 'environment': env.id, 'cases': cases}
    from app.main import app
    import uvicorn
    release = threading.Event()
    requests = []

    class Target(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append(self.path)
            if self.path == '/slow':
                release.wait(25)
            body = json.dumps({'ok': True, 'path': self.path}).encode()
            self.send_response(200); self.send_header('Content-Type', 'application/json')
            self.end_headers(); self.wfile.write(body)

    @app.get('/__phase3_fixture')
    def identity():
        return {**fixture, 'requests': list(requests)}

    @app.post('/__phase3_release')
    def release_request():
        release.set()
        return {'released': True}

    @app.post('/__phase3_arm')
    def arm_request():
        release.clear()
        return {'armed': True}

    app.router.routes[0:0] = app.router.routes[-3:]
    del app.router.routes[-3:]
    target = ThreadingHTTPServer(('127.0.0.1', 8138), Target)
    threading.Thread(target=target.serve_forever, daemon=True).start()
    try:
        uvicorn.run(app, host='127.0.0.1', port=8137)
    finally:
        release.set(); target.shutdown()


def verify():
    out = Path(os.environ.get('PHASE3_API_EVIDENCE_DIR', str(ROOT / 'docs/test-reports/review/20261216-phase3/api-runtime')))
    assert out.resolve().is_relative_to((ROOT / 'docs/test-reports').resolve())
    out.mkdir(parents=True, exist_ok=False)
    runtime = Path(tempfile.mkdtemp(prefix='autotest-phase3-api-'))
    events = []

    def api(path, body=None, method=None, expected=200):
        req = Request(BASE + path, data=None if body is None else json.dumps(body).encode(),
                      headers={'Content-Type': 'application/json'}, method=method)
        try:
            with urlopen(req, timeout=45) as response:
                code, value = response.status, json.load(response)
        except HTTPError as error:
            code, value = error.code, json.load(error)
        events.append({'method': req.get_method(), 'path': path, 'status': code, 'body': value})
        (out / 'events.json').write_text(json.dumps(events, ensure_ascii=False, indent=2))
        assert code == expected, events[-1]
        return value

    def finish(run):
        for _ in range(150):
            result = api(f'/api/executions/{run["execution_id"]}')
            if result['execution']['status'] != 'running':
                return result
            time.sleep(.2)
        raise AssertionError('Synthetic execution did not finish')

    def wait_first_request(count):
        for _ in range(150):
            state = api('/__phase3_fixture')
            if state['requests'].count('/slow') == count:
                return
            time.sleep(.1)
        raise AssertionError('Real first request did not reach the target')

    env = {'HOME': '/tmp/autotest-stage12-home',
           'PATH': '/Users/wanghongjian/.npm-global/bin:/usr/local/bin:/usr/bin:/bin',
           'TMPDIR': '/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'PHASE3_API_RUNTIME': str(runtime)}
    summary = {'runtime': str(runtime), 'checks': [], 'passed': False}
    with (out / 'server.log').open('x') as log:
        process = subprocess.Popen([sys.executable, __file__, '--server'], cwd=ROOT, env=env,
                                   stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise AssertionError('Synthetic server failed to start; inspect server.log')
                try:
                    with urlopen(BASE + '/__phase3_fixture', timeout=.5) as response:
                        fixture = json.load(response)
                    assert fixture['fixture'] == IDENTITY and fixture['synthetic'] is True
                    break
                except OSError:
                    time.sleep(.2)
            else:
                raise AssertionError('Synthetic server readiness timed out')
            environment = fixture['environment']
            normal = {'environment_id': environment, 'levels': ['P2']}
            preview = api('/api/executions/preview', normal)
            assert preview['total'] == 1 and preview['skipped_stale'] == 1
            assert preview['project_id'] == fixture['project']
            run = api('/api/executions', {**normal, 'expected_selection_digest': preview['selection_digest'], 'wait': False})
            result = finish(run)
            assert result['execution']['passed'] == 1 and result['execution']['failed'] == 0, result
            assert api('/__phase3_fixture')['requests'] == ['/a-normal']
            summary['checks'].append('confirmed project A sent only A approved non-stale request through real pytest')
            api('/api/executions', {**normal, 'statuses': ['draft']}, expected=400)
            old = api('/api/executions/preview', normal)
            api(f'/api/testcases/{fixture["cases"]["a-normal"]}', {'name': 'a-normal-edited', 'reason': '合成预演竞态验证'}, 'PATCH')
            api('/api/executions', {**normal, 'expected_selection_digest': old['selection_digest']}, expected=409)
            summary['checks'].append('draft rejected; changed preview returned 409 before execution')
            race = {'environment_id': environment, 'levels': ['P0', 'P1'], 'wait': False}
            run = api('/api/executions', race)
            wait_first_request(1)
            api(f'/api/testcases/{fixture["cases"]["second"]}', {'request': {'method': 'GET', 'path': '/changed'}, 'reason': '合成运行中编辑'}, 'PATCH')
            api('/__phase3_release', {})
            result = finish(run)
            assert result['execution']['passed'] == 1 and result['execution']['failed'] == 1, result
            assert len(result['results']) == 2 and any(row['status'] == 'error' for row in result['results'])
            assert api('/__phase3_fixture')['requests'] == ['/a-normal', '/slow']
            summary['checks'].append('editing second case during first HTTP request blocked second dispatch with explicit error')
            api(f'/api/testcases/{fixture["cases"]["second"]}', {'status': 'approved', 'reason': '仅合成夹具确认'}, 'PATCH')
            api('/__phase3_arm', {})
            run = api('/api/executions', race)
            wait_first_request(2)
            api('/api/environments', {'id': environment, 'name': '合成API环境A', 'project_id': fixture['project'],
                'base_url': TARGET + '/changed-environment', 'token': 'synthetic-runtime-token', 'allow_hosts': ['127.0.0.1']})
            api('/__phase3_release', {})
            result = finish(run)
            assert result['execution']['passed'] == 1 and result['execution']['failed'] == 1, result
            assert api('/__phase3_fixture')['requests'] == ['/a-normal', '/slow', '/slow']
            summary['checks'].append('editing environment during first HTTP request blocked all remaining dispatches')
            manifests = list((runtime / 'allure').glob('exec-*/input-contract-*.json'))
            assert len(manifests) == 3
            for manifest in manifests:
                value = manifest.read_text()
                assert 'synthetic-runtime-token' not in value and TARGET not in value and '/changed' not in value
                assert manifest.stat().st_mode & 0o777 == 0o600
            summary['checks'].append('private manifests contain only keyed fingerprints and IDs, no request/token/target plaintext')
            summary['passed'] = True
        finally:
            (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2))
            # This process owns the synthetic target and platform only. Release
            # its bounded fixture barrier before stopping, never a real service.
            try:
                api('/__phase3_release', {})
            except Exception:
                pass
            process.terminate()
            process.wait(timeout=35)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    serve() if '--server' in sys.argv else verify()
