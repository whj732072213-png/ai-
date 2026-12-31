"""环境门禁测试夹具（显式路径运行，不被默认 pytest tests 收集）。

用于 `test_runtime_env.py` 以子进程验证 `conftest.py` 的 node_contract 门禁：
- Node 缺失/过低时：纯 Python 测试照常运行；Node 标记测试只保留 1 项报错，其余明确未执行；
- Node 满足时：所有标记测试正常运行。
"""
import pytest

from app.core.runtime_env import require_node_toolchain


def test_pure_python_does_not_need_node():
    assert 1 + 1 == 2


@pytest.mark.node_contract
def test_marked_node_a():
    assert require_node_toolchain()


@pytest.mark.node_contract
def test_marked_node_b():
    assert require_node_toolchain()
