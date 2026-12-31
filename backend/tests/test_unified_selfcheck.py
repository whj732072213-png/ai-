"""No app startup or HTTP writes in these entry-point regression tests."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def test_reject_real_storage_as_selfcheck_output(tmp_path):
    dist = tmp_path / 'dist'
    (dist / 'assets').mkdir(parents=True)
    (dist / 'index.html').write_text('test')
    result = subprocess.run(
        [sys.executable, '-I', '-B', str(ROOT / 'scripts/run-platform-selfcheck.py'),
         '--dist', str(dist), '--output', str(ROOT / 'backend/storage')],
        capture_output=True, text=True, cwd=tmp_path, timeout=15,
    )
    assert result.returncode != 0
    assert '请使用独立证据目录' in result.stderr


def test_online_markers_match_noninteractive_long_chain(monkeypatch, tmp_path):
    monkeypatch.setenv('ATP_ACCEPTANCE_OUT', str(tmp_path))
    spec = importlib.util.spec_from_file_location('seed_acceptance', ROOT / 'scripts/seed-platform-ui-acceptance.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    pages = json.loads((ROOT / 'e2e-runner/scripts/workstation-pages.json').read_text())
    assert len(pages) == len({p for p, _ in pages}) == 17
    steps = mod.LONG_SETUP + mod.LONG_A + mod.LONG_B
    assert len(steps) == len(pages) * 3
    for index, (path, marker) in enumerate(pages):
        assert steps[3*index:3*index+3] == [mod.nav(path), mod.wait(marker), mod.avis(marker)]


def test_selfcheck_separates_readonly_navigation_from_isolated_inspection(monkeypatch, tmp_path):
    """纯导航可观察。打开菜单、抽屉仍需隔离，不能含保存或审核动作。"""
    from app.e2e.validation import (
        compute_requires_isolation, requires_write_effective,
        scenario_has_assertion, validate_scenario_structure,
    )

    monkeypatch.setenv('ATP_ACCEPTANCE_OUT', str(tmp_path))
    spec = importlib.util.spec_from_file_location('ui_inspection', ROOT / 'scripts/seed-platform-ui-acceptance.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for scenario in mod.SCENARIOS:
        name = scenario['code']
        steps = scenario['steps']
        cleanup = scenario['cleanup_steps']
        assert not validate_scenario_structure(steps, cleanup), name
        assert not requires_write_effective(steps, cleanup), name
        assert scenario_has_assertion(steps), name
        assert compute_requires_isolation(steps + cleanup) == name.startswith('platform-btn-'), name
