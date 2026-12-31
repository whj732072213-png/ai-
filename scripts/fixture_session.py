"""113. 本机测试的独占样本。示例见 docs/05 的隔离测试数据。

    with samples(project, preparation) as batch:
        before = batch.data()
        after = batch.simulate()

不接受主机、凭据、SQL 或外部脚本，异常离开也尝试清理。突然断电后请从数据记录核对。
"""
import argparse
from contextlib import contextmanager
import http.client
import json
import sys
from uuid import uuid4


class FixtureError(RuntimeError):
    pass


def _send(port, path, body=None):
    server = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        raw = None if body is None else json.dumps(body).encode()
        server.request("GET" if raw is None else "POST", path, raw, {"Content-Type": "application/json"})
        response = server.getresponse()
        if response.status != 200:
            raise FixtureError(f"本机样本请求被拒绝（HTTP {response.status}），请核对项目、来源版本和未清理批次。")
        try:
            reply = json.loads(response.read(512 * 1024))
        except ValueError as exc:
            raise FixtureError("本机返回的样本格式无法核实。") from exc
        if not isinstance(reply, dict):
            raise FixtureError("未收到批次信息。")
        return reply
    finally:
        server.close()


_IO = (OSError, http.client.HTTPException)


class Session:
    def __init__(self, port, project, preparation, owner):
        self._port, self._project, self._source, self._owner = port, project, preparation, owner
        self.id = None
        self._state = {}
        self.cleaned = False

    def _accept(self, item):
        if (
            not item.get("exclusive")
            or item.get("project_id") != self._project
            or item.get("preparation_id") != self._source
            or not item.get("verified")
            or type(item.get("id")) is not int
            or item["id"] < 1
            or (self.id and self.id != item["id"])
        ):
            raise FixtureError("批次归属无法确认，请从本机数据记录核对。")
        self.id = item["id"]
        self._state = item
        self.cleaned = item["status"] == "cleaned" and item["count"] == 0 and item["rows"] == []
        return item

    def _refresh(self):
        return self._accept(_send(self._port, f"/api/fixtures/{self.id}?project_id={self._project}"))

    def data(self):
        current = self._state
        data = _send(
            self._port,
            f"/api/fixtures/{self.id}/data?project_id={self._project}&revision={current['revision']}",
        )
        if (
            data.get("synthetic") is not True
            or data.get("schema") != "atp-fixtures/v1"
            or data.get("project_id") != self._project
            or data.get("batch_id") != self.id
            or data.get("preparation_id") != self._source
            or data.get("revision") != current["revision"]
            or data.get("rows") != current["rows"]
        ):
            raise FixtureError("数据与已申请的本机样本不一致。")
        return data

    def _change(self, action):
        body = {key: self._state[key] for key in ("revision", "token", "project_id")}
        return self._accept(
            _send(
                self._port, f"/api/fixtures/{self.id}/actions", dict(body, action=action, owner=self._owner)
            )
        )

    def simulate(self):
        self._change("exercise")
        return self.data()

    def restore(self):
        self._change("restore")
        return self.data()

    def _finish(self):
        # 如果变更已提交但回包丢失，先按原始批次回查，绝不凭需求编号清理。
        for _ in range(2):
            try:
                self._refresh()
                if not self.cleaned:
                    self._change("cleanup")
                if self.cleaned:
                    return
            except _IO:
                continue
        raise FixtureError(f"未确认批次 {self.id} 清理完成，请在数据记录核对余量。")


@contextmanager
def samples(
    project: int,
    preparation: int,
    *,
    version: str | None = None,
    recipe: str | None = None,
    snapshot: str | None = None,
    port: int = 8000,
):
    """每次独占。version 可指定已核实的准备单 edit_token，版本漂移时停止申请。"""
    if any(type(n) is not int or n <= 0 for n in (project, preparation, port)) or port > 65535:
        raise FixtureError("项目、准备单和本机端口必须为正整数。")
    path = f"/api/fixtures/plans/{preparation}?project_id={project}"
    plan = _send(port, path)
    if (
        plan.get("project_id") != project
        or plan.get("preparation_id") != preparation
        or not plan.get("edit_token")
        or (version is not None and version != plan.get("edit_token"))
    ):
        raise FixtureError("准备单身份或版本已变化。")
    if snapshot is not None and not any(
        opt.get("key") == recipe and opt.get("snapshot") == snapshot for opt in plan.get("options", [])
    ):
        raise FixtureError("准备单或模板已变化，请从当前准备单重新复制命令。")
    key = uuid4().hex
    item = Session(port, project, preparation, key)
    body = dict(
        project_id=project,
        preparation_id=preparation,
        request_id=key,
        edit_token=plan["edit_token"],
        recipe=recipe,
        exclusive=True,
    )
    try:
        start = _send(port, "/api/fixtures", body)
    except _IO:
        # 重试仍带同一次请求标识，避免重复创建。
        start = _send(port, "/api/fixtures", body)
    item._accept(start)
    try:
        if item.cleaned or not start.get("can_use") or start.get("status") != "ready":
            raise FixtureError("本批未处于可使用的初始状态。")
        yield item
    finally:
        item._finish()


def main(argv=None):
    parser = argparse.ArgumentParser(description="在本机隔离库取一批合成样本，模拟变化并自动清理。")
    parser.add_argument("--project", required=True, type=int)
    parser.add_argument("--preparation", required=True, type=int)
    parser.add_argument("--recipe")
    parser.add_argument("--snapshot")
    parser.add_argument("--port", default=8000, type=int)
    args = parser.parse_args(argv)
    try:
        with samples(
            args.project, args.preparation, port=args.port, recipe=args.recipe, snapshot=args.snapshot
        ) as batch:
            before = batch.data()
            after = batch.simulate()
            if before["rows"] == after["rows"] or before["rows"][-1] != after["rows"][-1]:
                raise FixtureError("预期变化或未改动的对照项不符。")
        print(
            json.dumps(
                dict(
                    synthetic=True,
                    batch=batch.id,
                    recipe=before["recipe"],
                    prepared=len(before["rows"]),
                    changed=sum(a != b for a, b in zip(before["rows"], after["rows"])),
                    cleaned=batch.cleaned,
                    remaining=0,
                )
            )
        )
        return 0
    except FixtureError as exc:
        print(str(exc), file=sys.stderr)
    except _IO:
        print("无法确认本机响应，请恢复连接后核对数据记录。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
