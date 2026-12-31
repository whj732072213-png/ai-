"""Reproducible synthetic core journey against verify-core-loop-server.py only."""
import json
import os
from pathlib import Path
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
assert not (ROOT / 'backend/.env').exists()
assert ROOT != Path('/Users/wanghongjian/Documents/autotest-platform')
BASE = 'http://127.0.0.1:8127/api'
OUT = Path(os.environ.get('CORE_LOOP_EVIDENCE_DIR', str(ROOT / 'docs/test-reports/review/20261216-core-loop')))
OUT.mkdir(parents=True, exist_ok=True)
assert not (OUT / 'core-http-events.json').exists(), 'Choose a fresh CORE_LOOP_EVIDENCE_DIR; preserve prior evidence'
with urlopen('http://127.0.0.1:8127/__core_loop_fixture', timeout=5) as response:
    assert json.load(response) == {'fixture': 'autotest-core-loop-v1', 'synthetic': True, 'target_port': 8128}
events = []

def api(path, body=None, method=None):
    req = Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                  headers={'Content-Type': 'application/json'}, method=method)
    try:
        with urlopen(req, timeout=60) as r:
            value = json.load(r)
    except HTTPError as e:
        raise AssertionError(f'{req.get_method()} {path}: {e.code} {e.read().decode()}') from e
    events.append({'method': req.get_method(), 'path': path, 'result': value})
    (OUT / 'core-http-events.json').write_text(json.dumps(events, ensure_ascii=False, indent=2))
    return value

def job(response):
    if not response.get('job_id'):
        return response
    for _ in range(120):
        result = api('/jobs/' + str(response['job_id']))
        if result['status'] not in ('pending', 'queued', 'running', 'preparing'):
            assert result['status'] == 'succeeded', result
            return result
        time.sleep(.25)
    raise AssertionError('Job did not finish')

def approve(kind, ident):
    body = {'ids': [ident], 'action': 'approve', 'reason': '合成验收夹具逐项确认', 'dry_run': True}
    api('/' + kind + '/bulk-review', body)
    api('/' + kind + '/bulk-review', {**body, 'dry_run': False})

stamp = str(time.time_ns())
p = api('/projects', {'name': '核心闭环合成验收-' + stamp})['id']
d = api('/documents/raw', {'name': '只读状态需求.md', 'project_id': p,
        'raw': '# 只读状态需求\n打开只读状态页后，页面显示 CORE-READY 标识。'})['document_id']
job(api(f'/documents/{d}/analyze', {'wait': False, 'skip_cache': True}))
reqs = api(f'/requirements?project_id={p}')['items']
assert len(reqs) == 1, reqs
r = reqs[0]['id']
approve('requirements', r)
job(api(f'/requirements/{r}/testpoints/generate', {'wait': False}))
points = api(f'/testpoints?requirement_id={r}')['items']
point = next(x for x in points if x['title'] == '状态标识始终可见的页面检查')
t = point['id']
approve('testpoints', t)
job(api('/testpoints/generate-cases', {'test_point_ids': [t], 'wait': False}))
cases = api(f'/testcases?requirement_id={r}')['items']
assert len(cases) == 1, cases
c = cases[0]['id']
case = api(f'/testcases/{c}')
assert case['status'] == 'draft', case
original = case['steps']
api(f'/testcases/{c}', {'steps': ['编辑后的步骤内容 B'], 'reason': '合成版本闭环'}, 'PATCH')
diff = api(f'/testcases/{c}/versions/diff?from_version=1&to_version=2')
assert diff['changes']['steps']['from'] == original, diff
api(f'/testcases/{c}/rollback', {'version': 1, 'reason': '恢复合成原步骤'})
api(f'/testcases/{c}', {'steps': ['编辑后的步骤内容 C'], 'reason': '验证连续回滚'}, 'PATCH')
api(f'/testcases/{c}/rollback', {'version': 3, 'reason': '恢复回滚产生的版本'})
assert api(f'/testcases/{c}')['steps'] == original
approve('testcases', c)
preview = api('/e2e/ai/testcase-draft', {'test_case_id': c})
assert preview['degraded'] is False, preview
source = preview['source']
body = {'items': [{'test_case_id': c, 'expected_version': source['test_case_version'],
                  'expected_content_hash': source['test_case_hash']}], 'wait': True}
job(api('/e2e/ai/testcase-drafts/import', body))
scenarios = api(f'/e2e/scenarios?source_test_case_id={c}')['items']
assert len(scenarios) == 1 and scenarios[0]['review_status'] == 'draft', scenarios
s = scenarios[0]['id']
scenario = api(f'/e2e/scenarios/{s}')
assert scenario['source_test_case_id'] == c and scenario['source_test_point_id'] == t
assert scenario['requirement_id'] == r and scenario['project_id'] == p
job(api('/e2e/ai/testcase-drafts/import', body))
assert api(f'/e2e/scenarios?source_test_case_id={c}')['total'] == 1
api(f'/e2e/scenarios/{s}/approve', {'reason': '合成目标已核对定位与断言',
    'acks': {x: True for x in ('locators', 'assertions', 'cleanup', 'navigation', 'source_chain', 'source_version')}})
e = api('/e2e/environments', {'name': '合成只读页面', 'code': 'CORE-' + stamp,
        'base_url': 'http://127.0.0.1:8128', 'project_id': p, 'isolated': True})['id']
suite = api('/e2e/suites', {'name': '核心链路重复执行', 'project_id': p,
           'scenario_refs': [{'scenario_id': s, 'version': scenario['current_version']}]})['id']
runs = []
for i in range(2):
    run_id = api('/e2e/runs', {'suite_id': suite, 'environment_id': e})['run_id']
    for _ in range(180):
        result = api(f'/e2e/runs/{run_id}')
        if result['status'] not in ('queued', 'preparing', 'running'):
            assert result['status'] == 'passed', result
            assert result['passed_count'] == 1 and result['failed_count'] == 0, result
            break
        time.sleep(.5)
    else:
        raise AssertionError('Web execution timed out')
    runs.append(result)
    api(f'/e2e/runs/{run_id}/steps')
    api(f'/e2e/runs/{run_id}/artifacts')
assert api(f'/e2e/scenarios?source_test_case_id={c}')['total'] == 1
assert api(f'/testcases?requirement_id={r}')['total'] == 1
summary = {'project_id': p, 'document_id': d, 'requirement_id': r, 'test_point_id': t,
           'test_case_id': c, 'scenario_id': s, 'suite_id': suite, 'environment_id': e,
           'run_ids': [x['id'] for x in runs], 'run_statuses': [x['status'] for x in runs],
           'model': 'deterministic fixture; actual model quality not evaluated',
           'passed': True}
(OUT / 'core-http-summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2))
print(json.dumps(summary, ensure_ascii=False, indent=2))
