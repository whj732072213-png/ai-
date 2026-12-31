// 统一运行环境（2026-12-17）：Node 版本预检测试。
// 覆盖版本解析、策略边界（16/20.10 拒绝、20.11+/22 通过、21 拒绝）、CLI 提示与 JSON 输出。
import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import {
  MIN_MAJOR,
  MIN_MINOR,
  MIN_VERSION,
  checkNodeVersion,
  isSupportedNodeVersion,
  parseNodeMajor,
  parseNodeVersion,
} from "../../scripts/check-node-version.mjs";

const SCRIPT = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "scripts", "check-node-version.mjs");

test("T1：parseNodeVersion/parseNodeMajor 覆盖 16/20.10/20.11/21/22 边界与非法输入", () => {
  assert.equal(parseNodeMajor("v16.20.2"), 16);
  assert.equal(parseNodeMajor("16.9.1"), 16);
  assert.equal(parseNodeMajor("v20.0.0"), 20);
  assert.equal(parseNodeMajor("v20.10.0"), 20);
  assert.equal(parseNodeMajor("v20.11.0"), 20);
  assert.equal(parseNodeMajor("v20.19.0"), 20);
  assert.equal(parseNodeMajor("v22.18.0"), 22);
  assert.equal(parseNodeMajor("v23.1.0"), 23);
  assert.equal(parseNodeMajor(""), null);
  assert.equal(parseNodeMajor("bogus"), null);
  assert.equal(parseNodeMajor(undefined), null);
  assert.deepEqual(parseNodeVersion("v20.11.7"), { major: 20, minor: 11, patch: 7, raw: "v20.11.7" });
  assert.equal(parseNodeVersion("garbage"), null);
});

test("T1：统一 Node 策略（20.11+ 或 ≥22；21 拒绝），提示含最低版本与当前版本", () => {
  assert.equal(MIN_MAJOR, 20);
  assert.equal(MIN_MINOR, 11);
  assert.equal(MIN_VERSION, "20.11.0");
  for (const version of ["v20.11.0", "v20.11.1", "v20.19.0", "v22.0.0", "v22.18.0", "v23.1.0"]) {
    assert.equal(isSupportedNodeVersion(version), true, version);
    assert.equal(checkNodeVersion(version).ok, true, version);
  }
  for (const version of ["v16.20.2", "v20.0.0", "v20.10.0", "v21.0.0", "v21.2.0", "garbage"]) {
    assert.equal(isSupportedNodeVersion(version), false, version);
    const low = checkNodeVersion(version);
    assert.equal(low.ok, false, version);
    assert.match(low.minimum, /^20\.11/);
    assert.ok(low.reason.length > 0, version);
    assert.ok(low.remedy.length > 0, version);
    assert.ok(low.message.includes(version) || version === "garbage", version);
    assert.ok(low.message.includes("20.11"), version);
  }
});

test("T1：CLI 在当前 Node（≥20.11/22）下退出码 0", () => {
  const result = spawnSync(process.execPath, [SCRIPT], { encoding: "utf8" });
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stderr, /Node 版本预检通过/);
  assert.match(result.stderr, /Node ≥ 20\.11\.0/);
  assert.match(result.stderr, /解析路径：/);
});

test("T1：CLI 模拟 Node 16：退出码非 0，含当前/路径/最低/原因/解决办法", () => {
  const result = spawnSync(process.execPath, [SCRIPT], {
    encoding: "utf8",
    env: { ...process.env, CHECK_NODE_VERSION_FORCE: "v16.20.2" },
  });
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /Node 版本预检失败/);
  assert.match(result.stderr, /当前：v16\.20\.2/);
  assert.match(result.stderr, /解析路径：/);
  assert.match(result.stderr, /Node ≥ 20\.11\.0/);
  assert.match(result.stderr, /import\.meta\.dirname/);
  assert.match(result.stderr, /解决办法/);
});

test("T1：CLI 模拟 Node 20.10 拒绝 / 20.11 通过；--json 字段完整", () => {
  const low = spawnSync(process.execPath, [SCRIPT, "--json"], {
    encoding: "utf8",
    env: { ...process.env, CHECK_NODE_VERSION_FORCE: "v20.10.0" },
  });
  assert.notEqual(low.status, 0);
  const payload = JSON.parse(low.stdout);
  assert.equal(payload.ok, false);
  assert.equal(payload.current, "v20.10.0");
  assert.equal(payload.minimum, "20.11.0");
  assert.match(payload.range, /20\.11/);
  assert.ok(payload.nodePath);
  assert.ok(payload.reason.includes("import.meta.dirname"));
  assert.ok(payload.remedy.includes("PATH"));
  assert.ok(payload.message.includes("20.10.0"));

  const ok = spawnSync(process.execPath, [SCRIPT, "--json"], {
    encoding: "utf8",
    env: { ...process.env, CHECK_NODE_VERSION_FORCE: "v20.11.0" },
  });
  assert.equal(ok.status, 0, ok.stderr);
  const okPayload = JSON.parse(ok.stdout);
  assert.equal(okPayload.ok, true);
  assert.equal(okPayload.current, "v20.11.0");
});
