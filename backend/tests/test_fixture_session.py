"""113 本机脚本只能回收自己的批次。特意模拟测试断言异常、丢回包和意外并发。"""
from pathlib import Path
import importlib.util
import json

import pytest
from tests.test_fixture_batches import BASE, source, start, get, result
from tests.test_preparation import api


@pytest.fixture
def client(api, monkeypatch):
    entry = Path(__file__).resolve().parents[2] / "scripts" / "fixture_session.py"
    spec = importlib.util.spec_from_file_location("fixture_session", entry)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    c, sessions = api

    def dispatch(port, path, body=None):
        assert port == 8000 and path.startswith(BASE)
        res = c.post(path, json=body) if body else c.get(path)
        if res.status_code != 200:
            raise module.FixtureError(res.json()["detail"])
        return res.json()

    monkeypatch.setattr(module, "_send", dispatch)
    return module, c, source(c)


def test_automated_check_and_cleanup_even_on_failed_assertion(client):
    module, c, d = client
    with pytest.raises(AssertionError, match="业务测试失败"):
        with module.samples(11, d["id"]) as b:
            assert b.data()["rows"][0]["fields"]["state"] == "待审核"
            assert b.simulate()["rows"][0]["fields"]["inventory"] == "已释放"
            assert b.restore()["rows"][0]["fields"]["inventory"] == "已占用"
            raise AssertionError("业务测试失败")
    assert b.cleaned
    all_rows = result(c.get(BASE))
    assert all_rows["live"] == 0 and all_rows["total"] == 1


def test_automated_check_no_interference_with_interactive_batch(client):
    module, c, d = client
    original = start(c, d)
    with pytest.raises(module.FixtureError):
        with module.samples(11, d["id"]):
            pytest.fail("不得进到已有批次")
    assert get(c, original)["status"] == "ready"


@pytest.mark.parametrize("lost", ["prepare", "cleanup", "exercise"])
def test_lost_response_rechecks_own_state(client, monkeypatch, lost):
    module, c, d = client
    normal = module._send
    sent = []

    def lose(port, path, body=None):
        response = normal(port, path, body)
        if body and not sent and body.get("action", "prepare") == lost:
            sent.append(path)
            raise TimeoutError("interrupted")
        return response

    monkeypatch.setattr(module, "_send", lose)
    if lost == "exercise":
        with pytest.raises((module.FixtureError, TimeoutError)):
            with module.samples(11, d["id"]) as b:
                b.simulate()
    else:
        with module.samples(11, d["id"]) as b:
            assert b.data()["synthetic"]
    assert len(sent) == 1 and b.cleaned
    rows = result(c.get(BASE))
    assert rows["total"] == 1 and rows["live"] == 0


def test_automation_rejects_wrong_source_version(client):
    module, c, d = client
    with pytest.raises(module.FixtureError):
        with module.samples(11, d["id"], version="0" * 64):
            pytest.fail("不得自动升级审核过的范围")
    assert result(c.get(BASE))["total"] == 0


def test_cli_no_raw_prints(client, capsys):
    module, c, d = client
    assert module.main(["--project", "11", "--preparation", str(d["id"])]) == 0
    output = capsys.readouterr()
    record = json.loads(output.out)
    assert record["cleaned"] and record["remaining"] == 0
    assert not any(
        secret in output.out for secret in [d["text"], d["edit_token"], "request_id", "source_title"]
    )


def test_cli_requires_current_snapshot_for_copied_commands(client, capsys):
    module, c, d = client
    plan = result(c.get(BASE + "/plans/" + str(d["id"]), params={"project_id": 11}))
    selection = next(o for o in plan["options"] if o["key"] == "partial")
    assert len(selection["snapshot"]) == 16 and selection["snapshot"] not in plan["edit_token"]
    args = ["--project", "11", "--preparation", str(d["id"]), "--recipe", "partial", "--snapshot"]
    assert module.main(args + ["e" * 16]) == 1
    assert result(c.get(BASE))["total"] == 0
    assert module.main(args + [selection["snapshot"]]) == 0
    assert result(c.get(BASE))["live"] == 0
    capsys.readouterr()
    args[5] = "ticket"
    assert module.main(args + [selection["snapshot"]]) == 1
    assert result(c.get(BASE))["total"] == 1
