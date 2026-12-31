"""双端/三端 Schema 一致性门禁（docs/plans/49 T1.0 · 阶段 0 审查 H-7 转正）。

原则：Runner 实现能力（e2e-runner/src/schema.mjs）是唯一事实来源；
后端校验（app/e2e/validation.py）与前端编辑器常量（frontend/src/utils/e2eSteps.ts）
必须与之完全一致——任何一端新增/删除动作或定位器类型未同步其余两端时，本测试立即红。
"""
import re
from pathlib import Path

from app.e2e import validation

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_MJS = REPO_ROOT / "e2e-runner" / "src" / "schema.mjs"
E2E_STEPS_TS = REPO_ROOT / "frontend" / "src" / "utils" / "e2eSteps.ts"


def _extract_mjs_set(name: str) -> set[str]:
    """从 schema.mjs 提取 `(export )?const NAME = new Set([...]);` 的字符串字面量集合。"""
    text = SCHEMA_MJS.read_text(encoding="utf-8")
    match = re.search(rf"(?:export )?const {name} = new Set\(\[(.*?)\]\);", text, re.S)
    assert match, f"schema.mjs 中找不到 {name} 定义"
    return set(re.findall(r'"([A-Za-z_]+)"', match.group(1)))


def _extract_ts_array(name: str) -> set[str]:
    """从 e2eSteps.ts 提取 `export const NAME = [...];` 的字符串字面量集合。
    注意 TS 数组以 `]` 收尾（`as const` 在后），必须按第一个 `]` 截断，否则会吞掉后续常量。"""
    text = E2E_STEPS_TS.read_text(encoding="utf-8")
    match = re.search(rf"export const {name} = \[(.*?)\]", text, re.S)
    assert match, f"e2eSteps.ts 中找不到 {name} 定义"
    return set(re.findall(r'"([A-Za-z_]+)"', match.group(1)))


def test_actions_consistent_across_three_sides():
    runner = _extract_mjs_set("ACTIONS")
    frontend = _extract_ts_array("E2E_ACTIONS")
    assert runner == set(validation.ACTIONS), f"Runner 与后端动作集合不一致：{runner ^ set(validation.ACTIONS)}"
    assert frontend == set(validation.ACTIONS), f"前端与后端动作集合不一致：{frontend ^ set(validation.ACTIONS)}"


def test_locator_types_consistent_across_three_sides():
    runner = _extract_mjs_set("LOCATOR_TYPES")
    frontend = _extract_ts_array("E2E_LOCATOR_TYPES")
    assert runner == set(validation.LOCATOR_TYPES), f"Runner 与后端定位器集合不一致：{runner ^ set(validation.LOCATOR_TYPES)}"
    assert frontend == set(validation.LOCATOR_TYPES), f"前端与后端定位器集合不一致：{frontend ^ set(validation.LOCATOR_TYPES)}"


def test_wait_states_consistent():
    runner = _extract_mjs_set("WAIT_STATES")
    assert runner == set(validation.WAIT_STATES), f"Runner 与后端等待状态集合不一致：{runner ^ set(validation.WAIT_STATES)}"


def test_assert_actions_are_subset_of_actions():
    assert validation.ASSERT_ACTIONS <= validation.ACTIONS
