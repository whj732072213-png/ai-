"""本机 QA 服务器的独占样本、断言失败及进程异常退出。仅传入 verify-change-review 的临时端口。"""
from pathlib import Path
import json
import subprocess
import sys

from fixture_session import FixtureError, _send, samples


def run(port, source):
    assert port > 1024 and port != 8000
    script = Path(__file__).with_name("fixture_session.py")
    cli = subprocess.run(
        [sys.executable, str(script), "--project", "101", "--preparation", str(source), "--port", str(port)],
        capture_output=True,
        check=True,
        text=True,
        timeout=15,
    )
    summary = json.loads(cli.stdout)
    assert (
        summary["cleaned"]
        and summary["remaining"] == 0
        and summary["prepared"] == 5
        and summary["changed"] == 1
    )
    try:
        with samples(101, source, port=port) as active:
            assert active.data()["schema"] == "atp-fixtures/v1"
            after = active.simulate()
            assert after["rows"][0]["fields"]["inventory"] == "已释放"
            raise AssertionError("synthetic failure")
    except AssertionError as exc:
        assert str(exc) == "synthetic failure" and active.cleaned
    # 不使用信号或匹配机器上既有进程。进程自己在写完中间状态后退出。
    crash = """
from fixture_session import samples
import os,sys
with samples(101,int(sys.argv[2]),port=int(sys.argv[1])) as active:
    active.simulate()
    print(active.id,flush=True)
    os._exit(31)
"""
    lost = subprocess.run(
        [sys.executable, "-c", crash, str(port), str(source)],
        cwd=script.parent,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert lost.returncode == 31
    bid = int(lost.stdout)
    path = f"/api/fixtures/{bid}"
    orphan = _send(port, path + "?project_id=101")
    assert orphan["count"] == 5 and orphan["status"] == "changed" and orphan["exclusive"]
    try:
        with samples(101, source, port=port):
            raise AssertionError("must not borrow abandoned samples")
    except FixtureError:
        pass
    body = {k: orphan[k] for k in ("project_id", "revision", "token")}
    cleaned = _send(port, path + "/actions", dict(body, action="cleanup", release_abandoned=True))
    assert cleaned["count"] == 0 and not _send(port, "/api/fixtures?project_id=101&active=true")["total"]
    print("PASS 113 · 真实 HTTP 与脚本，正常退出、断言失败、异常退出后的独占保护和核对清理")
