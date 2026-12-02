import os
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer

from tests.e2e import Handler


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = os.environ.copy()
    env["ATP_EXPORT_BASE_URL"] = f"http://127.0.0.1:{port}"
    env["ATP_EXPORT_TOKEN"] = "demo-token"
    try:
        process = subprocess.run(
            [sys.executable, "-m", "pytest", "storage/exported_tests.py", "-q"],
            env=env,
            capture_output=True,
            text=True,
        )
        print((process.stdout or "")[-1500:])
        print((process.stderr or "")[-500:])
        assert process.returncode == 0, process.returncode
        print("EXPORT_RUN_OK")
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
