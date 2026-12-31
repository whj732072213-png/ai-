import { test } from "node:test";
import assert from "node:assert/strict";
import { createEvents, attachEventCollectors, scrubHeaders } from "../src/events.mjs";

test("scrubHeaders：敏感头整值替换为 ***，普通头保留", () => {
  const result = scrubHeaders({
    Authorization: "Bearer abc",
    Cookie: "session=1",
    "Set-Cookie": "x",
    "X-Api-Key": "k",
    "x-auth-token": "t",
    password: "p",
    "Content-Type": "application/json",
    Accept: "*/*",
  });
  assert.equal(result.Authorization, "***");
  assert.equal(result.Cookie, "***");
  assert.equal(result["Set-Cookie"], "***");
  assert.equal(result["X-Api-Key"], "***");
  assert.equal(result["x-auth-token"], "***");
  assert.equal(result.password, "***");
  assert.equal(result["Content-Type"], "application/json");
  assert.equal(result.Accept, "*/*");
});

test("事件采集上限：每类最多 200 条，不无限增长", () => {
  const handlers = {};
  const fakePage = { on: (event, callback) => (handlers[event] = callback) };
  const events = createEvents();
  attachEventCollectors(fakePage, events);
  for (let i = 0; i < 250; i += 1) handlers.console({ type: () => "log", text: () => `msg-${i}` });
  for (let i = 0; i < 250; i += 1) handlers.pageerror({ stack: `boom-${i}` });
  assert.equal(events.console.length, 200);
  assert.equal(events.pageErrors.length, 200);
  assert.deepEqual(events.network, []);
  assert.deepEqual(events.guardBlocks, []);
});
