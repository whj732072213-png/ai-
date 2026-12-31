"""阶段一 T3（2026-12-11）：Runner 子进程环境最小白名单 + T1 Node 版本启动检查。

- 白名单：只透传 Node 运行所需变量与任务认证变量；平台密钥/LLM Key/哨兵变量不得进入子进程。
- 测试通过替换 subprocess.Popen 捕获传入 env，不启动真实 Node/浏览器，不打印真实密钥。
"""
import os

from app.e2e import runner_manager


class _FakeVersionRun:
    def __init__(self, version: str, returncode: int = 0):
        self.stdout = version
        self.returncode = returncode


class _FakeProc:
    def __init__(self, pid: int = 4242):
        self.pid = pid
        self.stdout = iter([])  # 无进度事件
        self.stderr = None

    def wait(self) -> int:
        return 0

    def poll(self) -> int:
        return 0


def _launch(tmp_path, monkeypatch, captured: dict, extra_env=None):
    # 纯测试：不依赖本机存在 Node；版本检查与 Popen 均由假对象替代。
    monkeypatch.setattr(runner_manager.shutil, "which", lambda name: "/tmp/fake-node" if name == "node" else None)
    monkeypatch.setattr(runner_manager.subprocess, "run", lambda *a, **k: _FakeVersionRun("v22.18.0"))
    monkeypatch.setattr(
        runner_manager.subprocess,
        "Popen",
        lambda cmd, **kwargs: captured.update(kwargs) or _FakeProc(),
    )
    monkeypatch.setattr(runner_manager.process_owner, "record_owner", lambda *a, **k: None)
    task_file = tmp_path / "task.json"
    task_file.write_text("{}", encoding="utf-8")
    return runner_manager.launch_runner(
        task_file,
        tmp_path / "result.json",
        tmp_path / "cancel.json",
        lambda event: None,
        1,
        extra_env=extra_env,
    )


def test_build_runner_env_is_minimal_allowlist(monkeypatch):
    """白名单之外一律不透传（含平台密钥/LLM Key/哨兵变量）。"""
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("HOME", "/tmp/home")
    monkeypatch.setenv("TMPDIR", "/tmp/tmpdir")
    monkeypatch.setenv("ATP_SECRET_KEY", "platform-secret")
    monkeypatch.setenv("ATP_LLM_API_KEY", "sk-llm-secret")
    monkeypatch.setenv("ATP_LLM_BASE_URL", "http://llm.internal/v1")
    monkeypatch.setenv("ATP_SENTINEL_RANDOM", "sentinel")
    monkeypatch.setenv("PYTHONPATH", "/weird")

    env = runner_manager.build_runner_env()

    assert "PATH" in env and env["PATH"] == "/usr/bin"
    assert env["HOME"] == "/tmp/home"
    assert env["TMPDIR"] == "/tmp/tmpdir"
    assert env["PLAYWRIGHT_BROWSERS_PATH"] == str(runner_manager.BROWSERS_PATH)
    for secret in ("ATP_SECRET_KEY", "ATP_LLM_API_KEY", "ATP_LLM_BASE_URL", "ATP_SENTINEL_RANDOM", "PYTHONPATH"):
        assert secret not in env, f"{secret} 不得进入 Runner 子进程环境"
    assert set(env) <= set(runner_manager.RUNNER_ENV_ALLOWLIST)


def test_build_runner_env_allows_task_auth_vars(monkeypatch):
    """任务认证变量（F3 表单登录）可按需透传。"""
    env = runner_manager.build_runner_env(
        {"ATP_E2E_AUTH_USERNAME": "tester", "ATP_E2E_AUTH_PASSWORD": "s3cret"}
    )
    assert env["ATP_E2E_AUTH_USERNAME"] == "tester"
    assert env["ATP_E2E_AUTH_PASSWORD"] == "s3cret"


def test_build_runner_env_rejects_unknown_extra_key():
    """白名单之外的 extra_env 键 fail closed（不静默丢弃）。"""
    import pytest

    with pytest.raises(RuntimeError, match="白名单"):
        runner_manager.build_runner_env({"ATP_LLM_API_KEY": "secret"})


def test_launch_passes_allowlisted_env_only(tmp_path, monkeypatch):
    """launch_runner 传给 Popen 的 env 不含父进程秘密，含认证变量与运行变量。"""
    # 预置一个可找到的 fake node（版本检查已被替换，不会真正执行）
    fake_node = tmp_path / "node"
    fake_node.write_text("#!/bin/sh\nexit 0\n")
    fake_node.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}/usr/bin")
    monkeypatch.setenv("HOME", "/tmp/home")
    monkeypatch.setenv("ATP_SECRET_KEY", "platform-secret")
    monkeypatch.setenv("ATP_LLM_API_KEY", "sk-llm-secret")
    captured: dict = {}
    _launch(
        tmp_path,
        monkeypatch,
        captured,
        extra_env={"ATP_E2E_AUTH_USERNAME": "tester", "ATP_E2E_AUTH_PASSWORD": "s3cret"},
    )
    env = captured["env"]
    assert env["ATP_E2E_AUTH_USERNAME"] == "tester"
    assert env["ATP_E2E_AUTH_PASSWORD"] == "s3cret"
    assert "PATH" in env and "HOME" in env
    assert "ATP_SECRET_KEY" not in env
    assert "ATP_LLM_API_KEY" not in env


def test_launch_env_does_not_copy_whole_parent_env(tmp_path, monkeypatch):
    """回归防线：env 集合 ⊆ 白名单（防止未来改回 os.environ.copy()）。"""
    monkeypatch.setenv("SENTINEL_PARENT_ONLY", "x")
    captured: dict = {}
    _launch(tmp_path, monkeypatch, captured)
    assert set(captured["env"]) <= set(runner_manager.RUNNER_ENV_ALLOWLIST)


def test_check_node_version_boundaries(monkeypatch):
    """统一策略边界（2026-12-17）：16/20.10/21 拒绝；20.11+/22 通过；无法解析报错。"""
    for version in ("v22.18.0", "v22.0.0", "v20.11.0", "v20.11.1", "v23.1.0"):
        monkeypatch.setattr(
            runner_manager.subprocess,
            "run",
            lambda *a, version=version, **k: _FakeVersionRun(version),
        )
        assert runner_manager.check_node_version("node") is None, version

    for version in ("v16.20.2", "v20.0.0", "v20.10.0", "v21.2.0"):
        monkeypatch.setattr(
            runner_manager.subprocess,
            "run",
            lambda *a, version=version, **k: _FakeVersionRun(version),
        )
        error = runner_manager.check_node_version("node")
        assert error is not None and "Node ≥20.11" in error and version in error, version

    monkeypatch.setattr(
        runner_manager.subprocess,
        "run",
        lambda *a, **k: _FakeVersionRun("garbage", returncode=0),
    )
    assert "无法解析" in (runner_manager.check_node_version("node") or "")


def test_launch_rejects_unsupported_node_before_popen(tmp_path, monkeypatch):
    """Node 低于 20.11 或不受支持时启动即失败（Popen 不被调用），错误可读。"""
    import pytest

    monkeypatch.setattr(runner_manager.shutil, "which", lambda name: "/tmp/fake-node" if name == "node" else None)
    monkeypatch.setattr(runner_manager.subprocess, "run", lambda *a, **k: _FakeVersionRun("v16.20.2"))
    called: dict = {}
    monkeypatch.setattr(runner_manager.subprocess, "Popen", lambda *a, **k: called.setdefault("n", 0) or _FakeProc())
    task_file = tmp_path / "task.json"
    task_file.write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Node ≥20.11"):
        runner_manager.launch_runner(
            task_file,
            tmp_path / "result.json",
            tmp_path / "cancel.json",
            lambda event: None,
            1,
        )
    assert "n" not in called
