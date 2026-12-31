"""Launcher freshness and HTML cache policy; no production service or database access."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def launcher(tmp_path):
    root = tmp_path / "platform with spaces"
    root.mkdir()
    source = Path(__file__).resolve().parents[2] / "启动平台.command"
    shutil.copy2(source, root / source.name)
    for directory in ("backend/app", "backend/.venv/bin", "frontend/src", "frontend/public",
                      "frontend/scripts", "frontend/dist/assets", "frontend/node_modules", "scripts", "bin"):
        (root / directory).mkdir(parents=True, exist_ok=True)
    for filename in ("backend/app/main.py", "frontend/src/main.ts", "frontend/package.json",
                     "frontend/vite.config.ts", "frontend/dist/index.html", "frontend/dist/assets/old.js"):
        (root / filename).write_text("old")
        os.utime(root / filename, (100, 100))
    log = root / "calls.txt"
    programs = {
        "bin/curl": '#!/bin/bash\necho curl >> "$CALLS"\nif [ "${COLD:-0}" = 1 ] && [ ! -f "$CALLS.health" ]; then touch "$CALLS.health"; exit 1; fi\n',
        "bin/open": '#!/bin/bash\nprintf "open %s\\n" "$*" >> "$CALLS"\n',
        "bin/npm": '#!/bin/bash\necho npm >> "$CALLS"\n[ "${BUILD_FAIL:-0}" = 1 ] && exit 1\nwhile [ "$#" -gt 0 ]; do if [ "$1" = --outDir ]; then shift; out="$1"; fi; shift; done\n[ -n "${out:-}" ] || out="$PWD/dist"\nmkdir -p "$out/assets"\necho new > "$out/index.html"\necho new > "$out/assets/new.js"\n',
        "backend/.venv/bin/python": '#!/bin/bash\necho "python $*" >> "$CALLS"\n',
    }
    for name, script in programs.items():
        path = root / name
        path.write_text(script)
        path.chmod(0o755)

    def run(**extra):
        env = {"PATH": f"{root / 'bin'}:/usr/bin:/bin", "CALLS": str(log), "TMPDIR": str(tmp_path), **extra}
        result = subprocess.run(["/bin/bash", str(root / source.name)], env=env,
                                capture_output=True, text=True, timeout=15, cwd=tmp_path)
        return result, log.read_text() if log.exists() else ""
    return root, run


@pytest.mark.parametrize("changed", ["frontend/src/main.ts", "frontend/vite.config.ts",
                                    "frontend/public/logo.svg", "scripts/check-node-version.mjs"])
def test_running_launcher_refreshes_stale_frontend_without_restarting(launcher, changed):
    root, run = launcher
    (root / changed).write_text("updated")
    result, calls = run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "npm" in calls
    assert calls.index("npm") < calls.index("open ")
    assert "python " not in calls
    assert (root / "frontend/dist/index.html").read_text().strip() == "new"
    assert (root / "frontend/dist/assets/old.js").exists(), "Existing tabs still need old hashed assets"
    assert (root / "frontend/dist/assets/new.js").exists()
    assert "open http://127.0.0.1:8000/?launch=" in calls


def test_running_launcher_skips_build_when_current(launcher):
    _, run = launcher
    result, calls = run()
    assert result.returncode == 0
    assert "npm" not in calls and "python " not in calls
    assert "open http://127.0.0.1:8000/?launch=" in calls
    assert "接口自动化" in result.stdout


def test_launcher_keeps_published_build_when_new_build_fails(launcher):
    root, run = launcher
    (root / "frontend/src/main.ts").write_text("updated")
    result, calls = run(BUILD_FAIL="1")
    assert result.returncode != 0
    assert "open " not in calls and "python " not in calls
    assert (root / "frontend/dist/index.html").read_text() == "old"


def test_cold_launcher_builds_before_starting_and_records_pid(launcher):
    root, run = launcher
    (root / "frontend/dist/index.html").unlink()
    result, calls = run(COLD="1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "python -m app.cli initdb" in calls
    assert "--host 127.0.0.1 --port 8000" in calls
    assert calls.index("npm") < calls.index("python ")
    assert (root / "backend/storage/platform.pid").read_text().strip().isdigit()


@pytest.fixture
def spa_client(tmp_path):
    # Load the real entry module against a synthetic dist so backend tests also
    # work in fresh checkouts without an ignored frontend/dist build.
    dist = tmp_path / "frontend/dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>synthetic build</title>")
    source = Path(__file__).resolve().parents[1] / "app/main.py"
    spec = importlib.util.spec_from_file_location("navigation_test_main", source)
    module = importlib.util.module_from_spec(spec)
    module.__file__ = str(tmp_path / "backend/app/main.py")
    spec.loader.exec_module(module)
    return TestClient(module.app)


@pytest.mark.parametrize("url", ["/", "/executions?project_id=6", "/index.html", "/missing/page"])
def test_spa_html_revalidates_instead_of_reusing_old_entry(spa_client, url):
    response = spa_client.get(url)
    assert response.status_code == 200
    assert response.headers.get("cache-control") == "no-cache"
    assert "synthetic build" in response.text


def test_spa_cache_policy_does_not_turn_missing_api_into_html(spa_client):
    response = spa_client.get("/api/not-a-real-endpoint")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


@pytest.mark.parametrize("entry", ["启动平台.command", "运行UI自检.command"])
def test_command_can_find_supported_local_node_when_default_is_old(launcher, entry):
    root, run = launcher
    source = Path(__file__).resolve().parents[2]
    shutil.copy2(source / entry, root / entry)
    shutil.copy2(source / "scripts" / "check-node-version.mjs", root / "scripts")
    shutil.copy2(source / "scripts" / "prefer-supported-node.sh", root / "scripts")
    fallback = root / "home" / ".npm-global" / "bin"
    fallback.mkdir(parents=True)
    shutil.copy2(root / "bin/npm", fallback / "npm")
    for file, body in [
        (root / "bin/node", "exit 1"), (fallback / "node", "exit 0"),
        (root / "backend/.venv/bin/python", 'command -v node > "$HOME/used"'),
    ]:
        file.write_text("#!/bin/bash\n" + body + "\n")
        file.chmod(0o755)
    if entry == "启动平台.command":
        result, _ = run(HOME=str(root / "home"), COLD="1")
    else:
        result = subprocess.run(["/bin/bash", str(root / entry)], timeout=15,
                                env={"PATH": f"{root / 'bin'}:/usr/bin:/bin", "HOME": str(root / "home")})
    assert result.returncode == 0
    assert (root / "home/used").read_text().strip() == str(fallback / "node")
