"""项目资产注册契约，覆盖计数误覆盖、注册歧义和事务回滚。"""
import pytest

from app.core import project_assets as registry
from app.models import E2EScenario, Project, ReviewRecord
from tests.test_project_module_integrity import platform  # noqa: F401


@pytest.fixture
def empty(monkeypatch):
    monkeypatch.setattr(registry, "_ARCHIVE_HOOKS", {})
    monkeypatch.setattr(registry, "_COUNT_PROVIDERS", {})


def provider(db, pid):
    return {"extra": 1}


def hook(db, pid, now, apply):
    return {"other": 2}


@pytest.mark.parametrize("register,callback", [
    (registry.register_archive_hook, hook), (registry.register_count_provider, provider),
])
def test_reload_identical_callback_only(empty, register, callback):
    register("extra", callback)
    register("extra", callback)
    with pytest.raises(ValueError, match="extra"):
        register("extra", lambda *args: {})
    for key in ["", " ", " my", 1, None]:
        with pytest.raises(ValueError):
            register(key, callback)
    with pytest.raises(TypeError):
        register("none", None)
    with pytest.raises(TypeError):
        register("wrong", lambda x: {})


@pytest.mark.parametrize("value", [
    None, [], {"n": -1}, {"n": True}, {"n": 1.0}, {"n": "1"}, {"": 1}, {"id": 99},
    {"name": 1}, {"is_builtin": 1}, {"updated_at": 1}, {" x": 2},
])
def test_invalid_extra_counts_fail_closed(empty, value):
    registry.register_count_provider("ext", lambda db, pid: value)
    with pytest.raises(ValueError, match="ext"):
        registry.project_asset_counts(None, 1)


@pytest.mark.parametrize("kind", ["preview", "apply", "counts"])
def test_key_collisions_report_both_sources(empty, kind):
    register = registry.register_count_provider if kind == "counts" else registry.register_archive_hook
    register("one", lambda *args: {"collision": 1})
    register("two", lambda *args: {"collision": 2})
    call = {"preview": registry.project_archive_preview, "apply": registry.archive_project_assets,
            "counts": registry.project_asset_counts}[kind]
    with pytest.raises(ValueError) as exc:
        call(None, 1)
    assert all(token in str(exc.value) for token in ("one", "two", "collision"))


def test_failed_archive_does_not_commit_partial_changes(platform, monkeypatch):
    client, sessions = platform
    with sessions() as db:
        db.add(E2EScenario(id=5, name="未归档", code="active", project_id=1))
        db.commit()

    def inconsistent(db, pid, now, apply):
        return {"other": 2 if apply else 1}

    monkeypatch.setitem(registry._ARCHIVE_HOOKS, "extra", inconsistent)
    response = client.delete("/api/projects/1?confirm=true")
    assert response.status_code == 409
    with sessions() as db:
        assert db.get(Project, 1).status == "active"
        assert db.get(E2EScenario, 5).deleted_at is None
        assert db.query(ReviewRecord).count() == 0
