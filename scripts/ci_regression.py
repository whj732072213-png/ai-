"""显式加载的 pytest 选测插件。只处理本地计划和回执，不读平台库或业务地址。

从仓库根目录运行 python3 -m pytest -p scripts.ci_regression，带上计划和实际构建参数。
测试代码需独立标记 @pytest.mark.atp_case(project=1, case=2, version=1)。
只收集受信任目录。测试函数与测试环境由使用方提供。
"""
from pathlib import Path
import json

import pytest

from backend.app.reports import ci_contract as contract


def pytest_addoption(parser):
    group = parser.getgroup("atp", "本机回归选测")
    group.addoption("--atp-plan", help="只读 CI 计划 JSON")
    group.addoption("--atp-build", type=int, help="本次 CI 的实际构建编号")
    group.addoption("--atp-attempt", type=int, default=1, help="从 1 开始的复测序号")
    group.addoption("--atp-receipt", help="新的回执文件路径，禁止覆盖")


def pytest_configure(config):
    config.addinivalue_line("markers", "atp_case(project, case, version): 映射平台项目、用例编号及已核对版本")
    options = config.option
    if not options.atp_plan or not options.atp_build or not options.atp_receipt:
        raise pytest.UsageError("选测需要 --atp-plan、--atp-build 和 --atp-receipt。")
    if (
        options.collectonly
        or getattr(options, "setupplan", False)
        or getattr(options, "setuponly", False)
        or getattr(options, "numprocesses", 0)
        or getattr(options, "reruns", 0)
        or hasattr(config, "workerinput")
    ):
        raise pytest.UsageError("请使用单进程实际执行，按回执序号单独复测。")
    if not 1 <= options.atp_attempt <= contract.MAX_ATTEMPT:
        raise pytest.UsageError("请核对复测序号。")
    try:
        with Path(options.atp_plan).open("rb") as f:
            plan = contract.validate_plan(contract.parse(f.read(contract.MAX_SIZE + 1)))
    except (contract.Invalid, OSError):
        raise pytest.UsageError("计划不可用，未运行测试。") from None
    if plan["build_id"] != options.atp_build:
        raise pytest.UsageError("实际构建号与计划不一致，未运行测试。")
    target = Path(options.atp_receipt).absolute()
    if (
        target.exists()
        or target.is_symlink()
        or not target.parent.is_dir()
        or target.suffix.lower() != ".json"
    ):
        raise pytest.UsageError("请提供未使用的 JSON 回执路径并确认上级目录已存在。")
    config.pluginmanager.register(Selection(plan, target, options.atp_attempt), "atp-selection")


def _identity(item):
    markers = list(item.iter_markers("atp_case"))
    if not markers:
        return None
    mark = markers[0]
    if (
        len(markers) != 1
        or mark.args
        or set(mark.kwargs) != {"project", "case", "version"}
        or any(type(v) is not int or not 0 < v <= contract.MAX_ID for v in mark.kwargs.values())
    ):
        raise pytest.UsageError("每个映射只接受一个 atp_case 标记，参数为 project、case、version 三个正整数。")
    return mark.kwargs


class Selection:
    def __init__(self, plan, target, attempt):
        self.plan = plan
        self.target = target
        self.attempt = attempt
        self.expected = {x["id"]: x["version"] for x in plan["cases"]}
        self.nodes = {}
        self.stages = {}
        self.ready = False
        self.mapping_failed = False

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config, items):
        try:
            self._select(config, items)
        except pytest.UsageError:
            # pytest 在收集失败后的 finally 仍调用 collection_finish，不能覆盖原始错误。
            self.mapping_failed = True
            raise

    def _select(self, config, items):
        if config.option.collectonly:
            raise pytest.UsageError("请实际执行计划。")
        matched = {}
        outside = []
        for item in items:
            meta = _identity(item)
            if not meta or meta["project"] != self.plan["project_id"] or meta["case"] not in self.expected:
                outside.append(item)
                continue
            cid = meta["case"]
            if cid in matched or item.nodeid in self.nodes:
                raise pytest.UsageError(f"用例 {cid} 的映射重复。请只保留一条同项目同版本的测试映射。")
            if self.expected[cid] != meta["version"]:
                raise pytest.UsageError(
                    f"用例 {cid} 版本不一致。计划为 v{self.expected[cid]}，测试标记为 v{meta['version']}。"
                    "请核对测试逻辑与计划版本，更新映射或重新导出计划。"
                )
            matched[cid] = item
            self.nodes[item.nodeid] = cid
        missing = sorted(self.expected.keys() - matched.keys())
        if missing:
            keys = "、".join(f"{cid} v{self.expected[cid]}" for cid in missing)
            raise pytest.UsageError(f"缺少用例 {keys} 的测试映射。请核对项目和收集范围，补充对应的 atp_case 标记。")
        items[:] = [matched[i] for i in self.expected]
        config.hook.pytest_deselected(items=outside)

    @pytest.hookimpl(trylast=True)
    def pytest_collection_finish(self, session):
        if self.mapping_failed or session.testsfailed:
            return
        if len(session.items) != len(self.expected) or {i.nodeid for i in session.items} != self.nodes.keys():
            raise pytest.UsageError("测试收集后范围变化，未开始选测。")
        self.ready = True

    def pytest_runtest_logreport(self, report):
        cid = self.nodes.get(report.nodeid)
        if not cid:
            return
        stages = self.stages.setdefault(cid, {})
        if report.when in stages:
            stages[report.when] = "error"
        elif report.failed:
            stages[report.when] = "failed" if report.when == "call" else "error"
        elif report.skipped or hasattr(report, "wasxfail"):
            stages[report.when] = "skipped"
        else:
            stages[report.when] = "passed" if report.passed else "error"

    @staticmethod
    def _status(stages):
        for state in ("error", "failed", "skipped"):
            if state in stages.values():
                return state
        return "passed" if set(stages) == {"setup", "call", "teardown"} else "error"

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session, exitstatus):
        if not self.ready or exitstatus not in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED):
            return
        results = [
            dict(id=cid, version=version, status=self._status(self.stages[cid]))
            for cid, version in self.expected.items()
            if cid in self.stages
        ]
        receipt = {k: self.plan[k] for k in ("plan_id", "digest", "project_id", "build_id")}
        receipt.update(schema=contract.RECEIPT, attempt=self.attempt, results=results)
        summary = contract.summarize(receipt, self.plan)
        if summary["status"] != "reported_passed":
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
        elif exitstatus != pytest.ExitCode.OK:
            # 其他插件或收集阶段失败时不生成一份看似全过的回执。
            return
        try:
            with self.target.open("x", encoding="utf-8") as output:
                json.dump(receipt, output, indent=2)
                output.write("\n")
        except OSError:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
            reporter = session.config.pluginmanager.getplugin("terminalreporter")
            if reporter:
                reporter.write_line("无法创建新回执，未覆盖已有文件。", red=True)
