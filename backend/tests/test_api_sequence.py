"""方案78：原生步骤变量与顺序依赖；全部为隔离合成输入。"""
import json
import pytest
import httpx
import jsonschema
from app.runner import executor


def test_response_schema_recursive_refs_remain_compact_and_valid():
    from app.parsers.openapi import extract_api_specs
    node = {'type': 'object', 'required': ['name'], 'properties': {
        'name': {'type': 'string'},
        'left': {'$ref': '#/components/schemas/Node'},
        'right': {'$ref': '#/components/schemas/Node'}}}
    spec = {'components': {'schemas': {'Node': node}}, 'paths': {'/tree': {'get': {
        'responses': {'200': {'content': {'application/json': {'schema': {'$ref': '#/components/schemas/Node'}}}}}}}}}
    schema = extract_api_specs(spec)[0]['response_schema']
    assert len(json.dumps(schema)) < 5000
    jsonschema.validate({'name': 'root', 'left': {'name': 'leaf'}}, schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({'name': 'root', 'left': {'name': 123}}, schema)


def test_sequence_extract_render_random_and_secret_propagation(monkeypatch):
    from app.runner.sequence import SequenceContext
    ctx = SequenceContext()
    calls = []
    def target(method, url, **kwargs):
        calls.append((method, url, kwargs))
        payload = {'credential': 'SYNTHETIC-DYNAMIC-SECRET', 'id': 42} if len(calls) == 1 else {'echo': kwargs['json']['alias']}
        return 200, httpx.Headers(), json.dumps(payload).encode(), False
    monkeypatch.setattr(executor, '_request_with_limit', target)
    first = {'method': 'POST', 'path': '/login', 'extract': [
        {'name': 'session_key', 'source': 'json', 'path': '$.credential'},
        {'name': 'project_id', 'source': 'json', 'path': '$.id', 'sensitive': False}]}
    result = executor.execute_case(first, [{'type': 'status_code', 'expect': 200}],
                                   base_url='http://127.0.0.1:9001', token='', allow_hosts=['127.0.0.1'], context=ctx)
    assert result['status'] == 'passed'
    second = {'method': 'POST', 'path_template': '/projects/{project}', 'path_params': {'project': {'value': '{{project_id}}'}},
              'headers': {'X-Custom': '{{session_key}}'}, 'body': {'id': '{{project_id}}', 'alias': '{{session_key}}', 'title': 'task-{{suffix}}'},
              'variables': [{'name': 'suffix', 'type': 'uuid', 'sensitive': False}]}
    result = executor.execute_case(second, [{'type': 'status_code', 'expect': 200}],
                                   base_url='http://127.0.0.1:9001', token='', allow_hosts=['127.0.0.1'], context=ctx)
    assert result['status'] == 'passed'
    assert calls[1][1].endswith('/projects/42')
    assert calls[1][2]['json']['id'] == 42
    assert calls[1][2]['headers']['X-Custom'] == 'SYNTHETIC-DYNAMIC-SECRET'
    assert calls[1][2]['json']['title'].startswith('task-')
    assert 'SYNTHETIC-DYNAMIC-SECRET' not in json.dumps(result)
    assert SequenceContext().values == {}


def test_sequence_missing_variable_never_sends_request(monkeypatch):
    from app.runner.sequence import SequenceContext
    monkeypatch.setattr(executor, '_request_with_limit', lambda *a, **k: pytest.fail('不得发送请求'))
    result = executor.execute_case({'path': '/x', 'body': {'id': '{{missing}}'}}, [{'type': 'status_code', 'expect': 200}],
                                   base_url='http://127.0.0.1', token='', context=SequenceContext())
    assert result['status'] == 'error'
    assert 'missing' in result['error_message']


def test_required_extraction_failure_does_not_publish_partial_values(monkeypatch):
    from app.runner.sequence import SequenceContext
    ctx = SequenceContext()
    monkeypatch.setattr(executor, '_request_with_limit', lambda *a, **k: (200, httpx.Headers(), b'{"id":42}', False))
    result = executor.execute_case({'path': '/x', 'extract': [
        {'name': 'id', 'source': 'json', 'path': '$.id'},
        {'name': 'missing', 'source': 'json', 'path': '$.absent'}]}, [{'type': 'status_code', 'expect': 200}],
        base_url='http://127.0.0.1', token='', allow_hosts=['127.0.0.1'], context=ctx)
    assert result['status'] == 'error'
    assert 'id' not in ctx.values


def test_failed_assertion_does_not_publish_extraction(monkeypatch):
    from app.runner.sequence import SequenceContext
    ctx = SequenceContext()
    monkeypatch.setattr(executor, '_request_with_limit', lambda *a, **k: (401, httpx.Headers(), b'{"token":"secret-value"}', False))
    result = executor.execute_case({'path': '/login', 'extract': [{'name': 'token', 'source': 'json', 'path': '$.token'}]},
        [{'type': 'status_code', 'expect': 200}], base_url='http://127.0.0.1', token='', allow_hosts=['127.0.0.1'], context=ctx)
    assert result['status'] == 'failed'
    assert ctx.values == {}
    assert 'secret-value' not in json.dumps(result)


def test_positive_base_request_omits_optional_and_readonly_fields():
    from types import SimpleNamespace
    from app.testpoint.rules import build_base_request
    api = SimpleNamespace(path='/projects', method='POST', param_styles={}, auth_required=False,
        params_schema={'query.filter': {'required': False, 'schema': {'type': 'string'}},
                       'query.locale': {'required': True, 'schema': {'type': 'string', 'enum': ['zh']}}},
        request_body_schema={'schema': {'type': 'object', 'required': ['title', 'id'], 'properties': {
            'title': {'type': 'string'}, 'id': {'type': 'integer', 'readOnly': True},
            'optional': {'type': 'string'}}}})
    request = build_base_request(api)
    assert request['query'] == {'locale': 'zh'}
    assert set(request['body']) == {'title'}

from tests.test_phase3_execution_preview_api import sandbox
from app.models import TestCase, Execution


def test_sequence_preview_order_is_part_of_confirmation(sandbox):
    client, factory, ids = sandbox
    payload = {'environment_id': ids['env'], 'case_ids': [2, 1], 'execution_mode': 'sequence'}
    preview = client.post('/api/executions/preview', json=payload)
    assert preview.status_code == 200, preview.text
    assert preview.json()['case_ids'] == [2, 1]
    assert preview.json()['execution_mode'] == 'sequence'
    for changed in ({'case_ids': [1, 2]}, {'execution_mode': 'independent'}):
        response = client.post('/api/executions', json={**payload, **changed, 'expected_selection_digest': preview.json()['selection_digest']})
        assert response.status_code == 409, response.text
    with factory() as db: assert db.query(Execution).count() == 0


def test_sequence_preview_checks_variable_dependencies(sandbox):
    client, factory, ids = sandbox
    with factory() as db:
        first = db.get(TestCase, 1); second = db.get(TestCase, 2)
        first.request = {**first.request, 'extract': [{'name': 'object_id', 'path': '$.id', 'sensitive': False}]}
        second.request = {**second.request, 'query': {'id': '{{object_id}}'}}
        db.commit()
    base = {'environment_id': ids['env'], 'execution_mode': 'sequence'}
    assert client.post('/api/executions/preview', json={**base, 'case_ids': [1, 2]}).status_code == 200
    assert client.post('/api/executions/preview', json={**base, 'case_ids': [2, 1]}).status_code == 400
    assert client.post('/api/executions/preview', json=base).status_code == 400

from tests.test_phase3_execution_contract import factory, environment, seed, load
from app.models import Environment, ExecutionResult
from app.runner import service


def test_real_native_sequence_repeats_and_blocks_after_extraction_failure(factory):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from pathlib import Path
    import threading
    calls = []; titles = []; broken = [False]
    secret = 'NATIVE-SYNTHETIC-TOKEN'
    class Target(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0'))) or b'{}')
            calls.append(self.path)
            if self.path == '/login': payload = {'missing': True} if broken[0] else {'session': secret}
            else:
                assert self.headers.get('Authorization') == f'Bearer {secret}'
                titles.append(body['title']); payload = {'id': 42, 'title': body['title']}
            self.reply(payload)
        def do_GET(self):
            calls.append(self.path)
            assert self.headers.get('Authorization') == f'Bearer {secret}'
            self.reply({'id': 42, 'echo': secret})
        def reply(self, payload):
            body = json.dumps(payload).encode(); self.send_response(200)
            self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(body)))
            self.end_headers(); self.wfile.write(body)
        def log_message(self, *args): pass
    target = ThreadingHTTPServer(('127.0.0.1', 0), Target)
    thread = threading.Thread(target=target.serve_forever, daemon=True); thread.start()
    try:
        env_id = environment(factory)
        case_ids = [seed(factory) for _ in range(3)]
        requests = [
            {'method': 'POST', 'path': '/login', 'extract': [{'name': 'token', 'path': '$.session'}]},
            {'method': 'POST', 'path': '/projects', 'variables': [{'name': 'name', 'type': 'uuid', 'sensitive': False}],
             'body': {'title': '{{name}}'}, 'extract': [{'name': 'project_id', 'path': '$.id', 'sensitive': False}]},
            {'method': 'GET', 'path_template': '/projects/{id}', 'path_params': {'id': {'value': '{{project_id}}'}}},
        ]
        with factory() as db:
            env = db.get(Environment, env_id); env.base_url = f'http://127.0.0.1:{target.server_port}'; env.static_token = ''
            env.isolation_tag = "isolated"
            for ident, request in zip(case_ids, requests): db.get(TestCase, ident).request = request
            db.commit()
        for _ in range(2):
            with factory() as db:
                preview = service.preview_execution(db, environment_id=env_id, case_ids=case_ids, execution_mode='sequence')
                result = service.run_execution(db, environment_id=env_id, case_ids=case_ids, execution_mode='sequence', expected_selection_digest=preview['selection_digest'])
                assert result['status'] == 'completed', result
                assert result['passed'] == 3 and result['failed'] == 0
        assert calls == ['/login', '/projects', '/projects/42'] * 2
        assert titles[0] != titles[1]
        broken[0] = True; calls.clear()
        with factory() as db:
            result = service.run_execution(db, environment_id=env_id, case_ids=case_ids, execution_mode='sequence')
            assert result['passed'] == 0 and result['failed'] == 3
            rows = db.query(ExecutionResult).filter_by(execution_id=result['execution_id']).order_by(ExecutionResult.id).all()
            assert '提取失败' in rows[0].error_message
            assert all('未发送请求' in row.error_message for row in rows[1:])
            for row in db.query(ExecutionResult).all():
                assert secret not in json.dumps([row.request_snapshot, row.response_snapshot, row.error_message])
        assert calls == ['/login']
        for evidence in Path(service.settings.allure_results_dir).rglob('*.json'):
            assert secret not in evidence.read_text()
    finally:
        target.shutdown(); target.server_close(); thread.join(5)


def test_sequence_dispatch_rechecks_cancellation(factory, monkeypatch):
    case_ids = [seed(factory) for _ in range(2)]; env_id = environment(factory)
    with factory() as db:
        run, *_ = service._prepare_execution(db, environment_id=env_id, case_ids=case_ids, execution_mode='sequence')
        ident = run.id
    engine, data = load(factory, monkeypatch, ident)
    calls = []
    monkeypatch.setattr(engine, 'execute_case', lambda *a, **k: calls.append(1) or {'status':'passed','duration_ms':0,'error_message':'','request_snapshot':{},'response_snapshot':{}})
    assert engine._execute_prepared_case(data, data.cases[0])['status'] == 'passed'
    with factory() as db: db.get(Execution, ident).status = 'cancelled'; db.commit()
    assert engine._execute_prepared_case(data, data.cases[1])['status'] == 'error'
    assert calls == [1]


def test_generators_header_extraction_and_sanitize_preserve_status(monkeypatch):
    from app.runner.sequence import SequenceContext, VariableError, validate_config
    ctx = SequenceContext()
    request, _ = ctx.prepare({'variables': [
        {'name': 'n', 'type': 'random_int', 'min': 7, 'max': 7, 'sensitive': False},
        {'name': 'text', 'type': 'random_string', 'length': 20, 'sensitive': False},
        {'name': 'time', 'type': 'timestamp', 'sensitive': False}],
        'body': {'n': '{{n}}', 'text': '{{text}}', 'time': '{{time}}'}}, [])
    assert request['body']['n'] == 7
    assert len(request['body']['text']) == 20
    assert isinstance(request['body']['time'], int)
    monkeypatch.setattr(executor, '_request_with_limit', lambda *a, **k: (200, httpx.Headers({'X-Key':'passed'}), b'{}', False))
    result = executor.execute_case({'path':'/x', 'extract':[{'name':'secret', 'source':'header','path':'X-Key'}]},
        [{'type':'status_code','expect':200}], base_url='http://127.0.0.1', token='', allow_hosts=['127.0.0.1'], context=ctx)
    assert result['status'] == 'passed'
    assert ctx.values['secret'] == 'passed'
    with pytest.raises(VariableError): validate_config({'variables':[{'name':'x','type':'random_int','min':True}]})


def test_case_detail_versions_schema_and_edit_are_audited(sandbox):
    from app.models import Document, ApiSpec, TestPoint, TestCaseVersion, ReviewRecord
    client, factory, ids = sandbox
    with factory() as db:
        response = {'content': {'application/json': {'schema': {
            'type': 'object', 'properties': {'id': {'type': 'integer'}}}}}}
        raw = {'paths': {'/synthetic': {'get': {'responses': {'200': response}}}}}
        doc = Document(name='schema.json', content_hash='sequence-schema', project_id=ids['project'], raw=json.dumps(raw))
        db.add(doc); db.flush()
        spec = ApiSpec(document_id=doc.id, spec_hash='schema',method='GET',path='/synthetic',operation_id='read')
        db.add(spec); db.flush()
        case=db.get(TestCase,1); db.get(TestPoint,case.test_point_id).api_spec_id=spec.id
        db.add(TestCaseVersion(case_id=1,version=1,snapshot={'large': 'x'*100000})); db.commit()
        doc_id=doc.id
    before=client.get('/api/testcases/1').json()
    rebuilt=client.get('/api/testcases/1/response-schema')
    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()['schema']['properties']['id']['type']=='integer'
    assert client.get('/api/testcases/1').json()==before
    compact=client.get('/api/testcases/1/versions?include_snapshot=false')
    assert compact.status_code == 200 and len(compact.content)<1000 and 'snapshot' not in compact.json()[0]
    assert client.get('/api/testcases/1/versions').json()[0]['snapshot']['large']
    patch=client.patch('/api/testcases/1',json={'request':{**before['request'],'variables':[{'name':'suffix','type':'uuid','sensitive':False}]}})
    assert patch.status_code == 200, patch.text
    with factory() as db:
        case=db.get(TestCase,1)
        assert case.version==before['version']+1 and case.status=='draft' and case.manual_edited
        assert db.query(TestCaseVersion).filter_by(case_id=1).count()==2
        assert db.query(ReviewRecord).count()>0
        db.get(Document,doc_id).raw='invalid: [';db.commit()
    assert client.get('/api/testcases/1/response-schema').status_code==409
    invalid=client.patch('/api/testcases/1',json={'request':{'variables':[{'name':'x','type':'script'}]}})
    assert invalid.status_code==400


def test_selected_case_lookup_respects_scope_and_rejects_overflow(sandbox):
    client,_,ids=sandbox
    result=client.get('/api/testcases',params={'ids':'1,4','project_id':ids['project']})
    assert result.status_code==200 and [r['id'] for r in result.json()['items']]==[1]
    for invalid in ('0','-1','1,a','9223372036854775808','9'*5000):
        assert client.get('/api/testcases',params={'ids':invalid}).status_code==400


def test_export_does_not_silently_drop_runtime_variables(sandbox,tmp_path):
    from app.casegen.exporter import export_pytest
    _,factory,_=sandbox
    with factory() as db:
        case=db.get(TestCase,1);case.request={**case.request,'variables':[{'name':'title','type':'uuid'}]};db.commit()
        with pytest.raises(ValueError,match='运行时变量'):
            export_pytest(db,output=str(tmp_path/'sequence.py'),case_ids=[1])
    assert not (tmp_path/'sequence.py').exists()


def test_case_list_compact_mode_avoids_large_assertions(sandbox):
    client,factory,_=sandbox
    with factory() as db:
        db.get(TestCase,1).assertions=[{'type':'contains','expect':'x'*1000000}];db.commit()
    compact=client.get('/api/testcases',params={'ids':'1','include_payload':False})
    assert compact.status_code==200 and len(compact.content)<5000
    assert 'assertions' not in compact.json()['items'][0]
    assert len(client.get('/api/testcases',params={'ids':'1'}).json()['items'][0]['assertions'][0]['expect'])==1000000


def test_malformed_template_is_blocked_in_preview(sandbox):
    client,factory,ids=sandbox
    with factory() as db:
        case=db.get(TestCase,1);case.request={**case.request,'query':{'id':'{{invalid.name}}'}};db.commit()
    response=client.post('/api/executions/preview',json={'environment_id':ids['env'],'case_ids':[1],'execution_mode':'sequence'})
    assert response.status_code==400 and '引用格式无效' in response.text


def test_dynamic_secret_encoded_in_path_is_redacted(monkeypatch):
    from app.runner.sequence import SequenceContext
    from urllib.parse import quote
    secret='synthetic secret/a+b?c=d'
    ctx=SequenceContext();ctx.values['alias']=secret;ctx._remember_secret(secret)
    monkeypatch.setattr(executor,'_request_with_limit',lambda *a,**k:(200,httpx.Headers(),b'{}',False))
    result=executor.execute_case({'path_template':'/objects/{id}','path_params':{'id':{'value':'{{alias}}'}}},
        [{'type':'status_code','expect':200}],base_url='http://127.0.0.1',token='',allow_hosts=['127.0.0.1'],context=ctx)
    assert result['status']=='passed'
    assert secret not in json.dumps(result) and quote(secret,safe='') not in json.dumps(result)
    assert result['request_snapshot']['url'].endswith('/***')
    monkeypatch.setattr(executor,'_request_with_limit',lambda *a,**k:pytest.fail('不得发送请求'))
    assert executor.execute_case({'path':'/x','body':'{{bad.name}}'},[],base_url='http://127.0.0.1',token='')['status']=='error'
