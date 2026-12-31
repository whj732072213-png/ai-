"""只验证隔离 Chromium 导出的计划。映射为常量，服务端只读回环，测试期间故意改一次计数。"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import json
import os
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.reports import ci_contract as contract

CASES = (
    (1, "A", "redeemed", True),
    (4, "B", "redeemed", False),
    (5, "B", "redeemed", False),
    (6, "C", "redeemed", False),
    (7, "C", "redeemed", False),
    (9, "A", "times", 1),
)


class Target(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        assert self.path in {"/redemptions?ticket=" + k for k in "ABC"}
        ticket = self.path[-1]
        self.server.calls.append(ticket)
        payload = {
            "ticket": ticket,
            "redeemed": ticket == "A",
            "times": (2 if self.server.fault else 1) if ticket == "A" else 0,
        }
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())


def suite(port):
    text = "import pytest,http.client,json,os\n"
    for cid, ticket, key, expected in CASES:
        text += f"""
@pytest.mark.atp_case(project=101,case={cid},version=1)
def test_{cid}():
    if {cid}==6 and os.getenv("SKIP_ONE")=="1":
        pytest.skip("controlled missing dependency")
    conn=http.client.HTTPConnection("127.0.0.1",{port},timeout=4)
    try:
        conn.request("GET","/redemptions?ticket={ticket}")
        data=json.loads(conn.getresponse().read())
        assert data["ticket"]=="{ticket}" and data["{key}"]=={expected}
    finally:
        conn.close()
"""
    return text


def compare(plan):
    assert plan["project_id"] == 101 and plan["build_id"] == 3501
    assert plan["cases"] == [dict(id=i, version=1) for i in (1, 4, 6, 9)]
    server = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        results = []
        with TemporaryDirectory(prefix="atp-ci-check-") as tmp:
            work = Path(tmp)
            (work / "plan.json").write_text(json.dumps(plan))
            (work / "test_scope.py").write_text(suite(server.server_port))
            for n, (mode, expected, calls) in enumerate(
                [("all", 0, "ABBCCA"), ("fault", 1, "ABCA"), ("skip", 1, "ABA"), ("retest", 0, "ABCA")]
            ):
                args = [sys.executable, "-m", "pytest", "-q", "--disable-warnings", "test_scope.py"]
                env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
                env.update(
                    PYTHONPATH=str(ROOT), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", SKIP_ONE=str(int(n == 2))
                )
                server.fault = n == 1
                server.calls = []
                if n:
                    args += [
                        "-p",
                        "scripts.ci_regression",
                        "--atp-plan",
                        "plan.json",
                        "--atp-build",
                        "3501",
                        "--atp-attempt",
                        str(n),
                        "--atp-receipt",
                        f"result{n}.json",
                    ]
                start = time.monotonic()
                proc = subprocess.run(args, capture_output=True, text=True, cwd=tmp, env=env, timeout=30)
                ms = round((time.monotonic() - start) * 1000)
                assert proc.returncode == expected, (mode, proc.stdout[-180:], proc.stderr[-100:])
                assert "".join(server.calls) == calls, (mode, server.calls)
                record = dict(mode=mode, calls=server.calls, ms=ms, code=proc.returncode)
                if n:
                    reply = contract.parse((work / f"result{n}.json").read_bytes())
                    summary = contract.summarize(reply, plan)
                    assert summary["failed"] == ([9] if n == 1 else []) and summary["skipped"] == (
                        [6] if n == 2 else []
                    )
                    record.update(receipt=reply)
                results.append(record)
        return results
    finally:
        server.shutdown()
        server.server_close()
        thread.join(4)


if __name__ == "__main__":
    print(
        json.dumps(
            compare(contract.validate_plan(contract.parse(sys.stdin.buffer.read(contract.MAX_SIZE + 1))))
        )
    )
