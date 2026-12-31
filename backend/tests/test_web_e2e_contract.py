"""Web E2E 对真实 OpenAPI、前端调用与关键响应分支的回归。"""
import json
from pathlib import Path
import subprocess

import pytest

from app.main import app

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
CONTRACT = FRONTEND / "scripts/contracts/e2e.openapi.json"
API = FRONTEND / "src/api/e2e.ts"
TYPES = FRONTEND / "src/api/e2e.contract.ts"


def _ops(spec):
    return {
        (method, path): operation["responses"]["200"]["content"]
        for path, methods in spec["paths"].items() if path.startswith("/api/e2e/")
        for method, operation in methods.items()
    }


@pytest.mark.parametrize("runs,count", [(False, 41), (True, 14)])
def test_web_routes_have_concrete_response_contracts(runs, count):
    ops = {k: v for k, v in _ops(app.openapi()).items()
           if ("/runs" in k[1] or k[1].endswith("/trend")) == runs}
    assert len(ops) == count
    for (method, path), content in ops.items():
        if path.endswith("/download"):
            assert set(content) == {"application/octet-stream"}
            assert content["application/octet-stream"]["schema"] == {"type": "string", "format": "binary"}
        else:
            schema = content["application/json"]["schema"]
            assert schema.get("$ref") or schema.get("anyOf"), (method, path, schema)


def test_environment_redacts_both_legacy_and_encrypted_fields():
    from app.api.e2e import _env_public
    from app.models import E2EEnvironment

    values = {"username": "tester", "password": "a", "auth_password": "b", "password_encrypted": "c"}
    env = E2EEnvironment(auth_config=values)
    result = _env_public(env)
    assert result["auth_config"] == {"username": "tester"}
    assert result["has_password"] is True
    assert env.auth_config == values and len(values) == 4


def _check(*args):
    return subprocess.run(
        ["node", "scripts/check-e2e-contract.mjs", *args],
        cwd=FRONTEND, capture_output=True, text=True, timeout=35,
    )


@pytest.mark.node_contract
def test_live_web_contract(tmp_path):
    spec = app.openapi()
    assert _ops(spec) == _ops(json.loads(CONTRACT.read_text()))
    live = tmp_path / "live.json"
    live.write_text(json.dumps(spec))
    for args in [(), ("--openapi", str(live))]:
        result = _check(*args)
        assert result.returncode == 0, result.stderr
        assert "55 个操作" in result.stdout


@pytest.mark.node_contract
@pytest.mark.parametrize("case", [
    "method", "route", "response", "file", "nested", "optional", "number",
    "nullable", "enum", "binary", "branch", "extra", "ref", "array",
])
def test_web_gate_rejects_drift(tmp_path, case):
    api, types = API.read_text(), TYPES.read_text()
    spec = json.loads(CONTRACT.read_text())
    models = spec["components"]["schemas"]
    paths = spec["paths"]
    if case == "method":
        api = api.replace("http.delete(", "http.get(", 1)
    elif case == "route":
        api = api.replace("/approve", "/reject", 1)
    elif case == "response":
        api = api.replace("Promise<Wire.E2ESuiteSaved>", "Promise<Wire.E2ESuite>", 1)
    elif case == "file":
        api = api.replace("artifacts/${artifactId}", "artifacts/${runId}")
    elif case == "nested":
        types = types.replace("phase_breakdown: E2EBreakdown", "phase_breakdown: any")
    elif case == "optional":
        models["E2EEnvironment"]["required"].remove("has_password")
    elif case == "number":
        models["E2EArtifact"]["properties"]["file_size"]["type"] = "number"
    elif case == "nullable":
        models["E2ERunDetail"]["properties"]["analysis"] = {"type": "object"}
    elif case == "enum":
        models["E2EConnection"]["properties"]["category"]["enum"].pop()
    elif case == "binary":
        path = next(key for key in paths if key.endswith("/download"))
        paths[path]["get"]["responses"]["200"]["content"] = {"application/json": {"schema": {}}}
    elif case == "branch":
        response = paths["/api/e2e/ai/testcase-drafts/import"]["post"]["responses"]["200"]
        response["content"]["application/json"]["schema"]["anyOf"].pop()
    elif case == "extra":
        paths["/api/e2e/new"] = paths["/api/e2e/environments"]
    elif case == "ref":
        response = paths["/api/e2e/suites"]["post"]["responses"]["200"]
        response["content"]["application/json"]["schema"]["$ref"] = "#/components/schemas/E2ESuite"
    elif case == "array":
        models["E2ESteps"]["properties"]["items"]["items"] = {"type": "string"}
    (tmp_path / API.name).write_text(api)
    (tmp_path / TYPES.name).write_text(types)
    live = tmp_path / "live.json"
    live.write_text(json.dumps(spec))
    result = _check("--source", tmp_path / API.name, "--openapi", live)
    assert result.returncode == 1 and "Web E2E 契约失败" in result.stderr, result.stdout + result.stderr
