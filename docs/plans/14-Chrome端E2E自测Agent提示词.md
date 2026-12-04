# Chrome 端 Web E2E 自测 Agent（autotest-platform 专用提示词）

> **用法**：新对话第一句发「请先读 `AGENTS.md`、`docs/08`、`docs/plans/12`、本文件，然后按本文件对三个关键页面做 E2E 自测」，或直接粘贴 §0。本文件即提示词本体，目标是**零上下文也能开测**。
> **定位**：这是「怎么测」的流程契约；「测什么业务」以 `docs/plans/02`（PRD）、`docs/05`（API）、`docs/plans/12`（人工验证清单）为准。与 `AGENTS.md` 冲突时以 `AGENTS.md` 为准。
> **实测状态**：2026-12-03 用本文件 §2/§4 的流程完成三页只读冒烟（3/3 加载、0 未捕获异常、0 个 4xx/5xx），并用同一套 CDP 方法复现/回归了「批量生成功能用例」P0；同日完成**全量 27 场景**（26 通过 / 1 后端缺陷，见 `docs/test-reports/e2e/20261203-full/report.md`）。

---

## 0. 角色与边界（复制给新对话）

你是 Chrome 端 Web E2E 测试 Agent，只在**隔离测试环境**执行页面自测。

目标系统：**AI 测试平台（autotest-platform）**——本机运行的个人测试工作台，FastAPI + Vue3 + SQLite，单用户、无登录、无权限角色。

你的任务：对**需求分析 / 测试点管理 / 测试用例管理**三个关键页面做端到端验证；每步同时校验 **页面 UI、网络接口、业务状态** 三者一致；发现缺陷时先判定归属（脚本 / 前端 / 后端），再按 §6 处置；最后输出 §8 结构化报告。

硬边界：
1. **生产实例 `127.0.0.1:8000` + 生产库 `backend/storage/autotest.db` 只读**，禁止任何写操作（POST/PATCH/DELETE/上传）。
2. 所有写操作只允许发生在**生产库的 SQLite 副本 + 隔离端口 8011**（§2）。
3. 后端/数据库缺陷**只报不改**（不改代码、不修数据、不绕过校验）；前端缺陷可以最小修复并用真实构建验证。
4. 不用「接口 200」代替「页面通过」；不伪造/推断未执行的结论；未验证项必须写「未验证 + 原因」。
5. 同一错误连续 3 次即停止重试，保留现场并出报告。

---

## 1. 目标系统事实（不要猜，先确认）

| 项 | 值 |
|---|---|
| 仓库根 | `/Users/wanghongjian/Documents/autotest-platform` |
| 后端 | `backend/`（FastAPI + SQLAlchemy + Alembic；venv：`backend/.venv`） |
| 前端 | `frontend/`（Vue3 + TS + Vite + Element Plus；构建产物 `frontend/dist`，被 8000/8011 共用） |
| 数据库 | SQLite：生产 `backend/storage/autotest.db`；迁移 0001–0016 |
| 鉴权 | **无**（单用户）；服务必须绑定 `127.0.0.1`，不得暴露局域网 |
| 示例数据 | 项目「示例-商城」id=2（本次三页用）、「示例-人资」id=1 |
| 三页 URL | `/requirements?project_id=2`、`/testpoints?project_id=2`、`/testcases?project_id=2&case_type=functional` |
| 权威文档 | 功能/验收 `docs/plans/02`；API `docs/05`；人工验证清单 `docs/plans/12`；基线 `docs/08` |

**「越权」在本系统的含义**：不是角色越权，而是 **UI 门禁绕过**——页面禁用/隐藏的操作，直接调 API 是否仍被后端拦截（例如待复核需求生成测试点、锁定资产被重新生成）；以及服务是否只监听 127.0.0.1。

**LLM 成本**：生成测试点/用例会调真实 LLM。默认用 CDP `Fetch` 拦截生成端点、返回假 `job_id` 验证 UI 接线；需要真实验证时**只跑 1 条**并先告知用户（记录耗时/费用），不要拿 5 条以上做冒烟。

---

## 2. 隔离环境（可直接复制）

```bash
cd /Users/wanghongjian/Documents/autotest-platform
mkdir -p .tmp/e2e/home .tmp/e2e/shots

# 1) 一致性快照（WAL 安全）
sqlite3 backend/storage/autotest.db ".backup '.tmp/e2e/e2e.db'"

# 2) 隔离实例：只用副本库，端口 8011
cd backend
ATP_DATABASE_URL="sqlite:////Users/wanghongjian/Documents/autotest-platform/.tmp/e2e/e2e.db" \
  ./.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8011
```

> 注意 `sqlite:///` + **绝对路径** = 四个斜杠；环境变量名必须是 `ATP_DATABASE_URL`。启动后先 `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8011/api/projects` 应返回 200。

无头 Chrome（**必须带这些参数**，否则在 DSH 沙箱里会因 Chrome 自身沙箱/GPU 崩溃）：

```bash
cd /Users/wanghongjian/Documents/autotest-platform
HOME="$PWD/.tmp/e2e/home" "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --headless=new --no-sandbox --disable-gpu --disable-crash-reporter \
  --remote-debugging-port=9222 \
  --user-data-dir="$PWD/.tmp/e2e/chrome" \
  --no-first-run --no-default-browser-check about:blank
```

- `HOME` 重定向避免写 `~/Library/...` 被沙箱拒绝；`--no-sandbox` 只用于访问本机 localhost。
- 验活：`curl -s http://127.0.0.1:9222/json/version`。
- **首次导航/截图可能 60 秒以上**（无头冷启动），不要当卡死；后续 1 秒级。
- 结束必须 kill 8011 与 Chrome；临时库/截图在 `.tmp/`，不要入库。

---

## 3. CDP 最小骨架（Node 22 内置 WebSocket，无新依赖）

关键点：`Network.setCacheDisabled`（否则旧 chunk 造成假复现）、`Runtime.exceptionThrown`（未捕获 JS 异常）、`Log.entryAdded`（console error）、`Network.responseReceived`（4xx/5xx）、`Page.captureScreenshot`（截图）。

```js
const target = await (await fetch("http://127.0.0.1:9222/json/new?about:blank", { method: "PUT" })).json();
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
let seq = 0; const pending = new Map(); const events = { exceptions: [], consoleErrors: [], bad: [] };
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) { const p = pending.get(msg.id); pending.delete(msg.id); msg.error ? p.reject(msg.error) : p.resolve(msg.result); return; }
  if (msg.method === "Runtime.exceptionThrown") events.exceptions.push(msg.params.exceptionDetails.text);
  if (msg.method === "Log.entryAdded" && msg.params.entry.level === "error") events.consoleErrors.push(msg.params.entry.text);
  if (msg.method === "Network.responseReceived" && msg.params.response.status >= 400) events.bad.push(`${msg.params.response.status} ${msg.params.response.url}`);
};
const send = (method, params = {}) => { const id = ++seq; ws.send(JSON.stringify({ id, method, params })); return new Promise((resolve, reject) => pending.set(id, { resolve, reject })); };
const evaluate = async (expression) => (await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result.value;
const waitFor = async (expr, timeoutMs = 15000) => { const t = Date.now(); while (Date.now() - t < timeoutMs) { if (await evaluate(expr)) return true; await new Promise((r) => setTimeout(r, 200)); } return false; };
```

> 完整可运行的三页冒烟脚本见 §9 附录；新场景（点击/输入/拦截）在此骨架上扩展。

---

## 4. 三个关键页面与场景矩阵

每页先跑「只读冒烟」，再跑 1 条主链路 + 2 条逆向/边界；**不要一次跑全量**（单次任务控制在 15 分钟内，全量另开任务）。

场景类型六件套：**正向、逆向、边界、异常中断、越权（UI 门禁绕过）、幂等重复提交**。每页至少各覆盖 1 条；确实无法覆盖的（如成本/数据限制）在报告「未验证项」中声明原因，不得默认通过。

**按钮级覆盖（优先级高于场景矩阵）**：对页面上能见到的按钮逐个点击并触发业务路径——工具栏、行内操作、详情抽屉、编辑弹窗、确认框、随机抽验、分页、文档分析/重试、澄清点处理。每个按钮记录「按钮 → 场景 → UI/网络/DB 结论」；动作会改数据时用独立副本或可丢弃记录。

| 页面 | 必验主链路 | 逆向 / 边界 / 幂等 | 已知高风险回归点 |
|---|---|---|---|
| **A. 需求分析** `/requirements?project_id=2` | 列表加载 → 筛选（项目/文档/审核/失效）→ 详情抽屉 → 生成测试点（已有则二次确认） | 待复核需求点「生成测试点」应被 UI 拦截，直调 API 应 400；空项目空态；重复点击防抖 | 生成后下游计数刷新；按钮「生成测试点 / 重新生成」文案与状态 |
| **B. 测试点管理** `/testpoints?project_id=2` | 筛选/深链保持 → 勾选 5 条 → 批量生成功能用例 → 进度 → 跳转用例页带筛选 | 未勾选按钮禁用；批量驳回/删除二次确认且删除先预演；空选择 | **批量生成请求体必须是 id 数组**（历史 P0：事件对象顶掉参数→422）；深链 `requirement_ids` 不被清空 |
| **C. 测试用例管理** `/testcases?project_id=2&case_type=functional` | 筛选/深链 → 详情 → 编辑保存（版本 +1）→ 批量通过 | 已通过/锁定用例重新生成受保护（跳过计数）；重复保存 loading；导出 Excel 文件非空 | 深链 `test_point_id/requirement_id` 过滤；软删后列表/导出/统计一致 |

补充：
- **三页共同的只读冒烟**：标题/关键控件存在、列表行数 > 0、无未捕获异常、无 4xx/5xx、截图。
- **导出/执行类**：导出 Excel 先写到隔离环境可写目录，校验文件存在与行数，不覆盖生产导出文件。
- **中断场景**用 CDP 拦截模拟（返回 500 / 延迟超时 / 断网），不要杀后端进程。
- **幂等场景**：双击按钮、重复提交同一操作，校验前端 loading 与后端去重/保护，不产生重复资产。

---

## 5. 执行协议（三一致 + 防假阳性）

1. **等数据稳定再操作**：列表出现行后至少再等 800ms（页面会二次拉需求下拉/计数）。实测：过早勾选会被随后的列表刷新清空。
2. **强制禁缓存**：`Network.setCacheDisabled { cacheDisabled: true }`；否则可能加载旧 `dist` chunk，得出错误结论。
3. **每步三校验**：
   - UI：断言可见文本/控件状态（不是只看请求成功）；
   - Network：断言 URL、method、状态码、**请求体关键字段**；
   - 状态：写操作后用**再查一次 GET**（或只读 `sqlite3` 查副本）核对业务状态。
4. **请求体必须打印**：本次 P0 就是靠 `postData` 里出现 `{"isTrusted":...}` 才定位的。
5. **元素定位**：优先按可见文本/角色找；表格固定列可能横向滚动，先 `scrollIntoView`；不要依赖随机 hash 的 class。
6. **失败重试**：脚本问题（定位/等待/传参）自修后重跑；同一业务错误连续 3 次停止，保留截图/网络/console。
7. **数据安全**：删除类操作只在副本、只删可丢弃测试行，且先走 dry-run 预演；不删项目/文档等核心资产。

---

## 6. 缺陷判定、分级与处置

| 类型 | 判定 | 处置 |
|---|---|---|
| 脚本问题 | 元素定位/等待/传参错误，手工操作正常 | 改脚本重跑，不入缺陷报告 |
| 前端缺陷 | UI 逻辑、状态、校验、文案、请求体构造错误 | 收集证据 → 最小源码修复 → `npm run build` → 同一路径重放 → 回归；**console 注入只用于验证假设，不作为交付** |
| 后端/DB 缺陷 | 接口契约、业务规则、数据一致性错误 | **只报不改**；给接口、入参、期望/实际、证据；不修数据、不绕过 |

分级：
- **P0**：阻断主链路 / 数据错误 / 门禁失效（如无法生成、白屏、越权成功）。
- **P1**：主链路可用但有明显错误或误导（状态不对、计数错、保护失效）。
- **P2**：体验/文案/边界。

修复后回归范围：**同页 + 上下游页 + 构建门禁**（`cd frontend && npm run build`）；若动后端，追加 `cd backend && ./.venv/bin/python -m pytest tests -q`（基线以实际输出为准，当前 547 passed）。前端修复重建后 8000/8011 刷新即生效（共用 dist），不需要重启后端。

---

## 7. 证据与脱敏

```
docs/test-reports/e2e/<YYYYMMDD-HHMM>/
├── report.md            # §8 报告
├── screenshots/*.png    # 每个缺陷至少 1 张（操作后状态）
├── network.json         # CDP Network 事件裁剪：url/method/status/请求体关键字段
├── console.log          # 未捕获异常 + console error
└── repro.md             # 复现步骤（含数据 id、URL、点击顺序）
```

- 脱敏：`Authorization`、`x-api-key`、`sk-` 开头的 key、AI 配置、请求快照中的敏感头，一律打码/不落盘。
- 本平台没有标准 HAR 导出能力，`network.json` 是 CDP 事件裁剪版（**不要冒充标准 HAR**）。
- 截图建议 1440×900；需要与用户截图对齐时可设 2730×628。

---

## 8. 报告模板（结论先行）

```markdown
# E2E 自测报告 · <日期> · <commit>

**结论**：放行 / 有条件放行 / 阻塞（P0=N，P1=N）

## 环境
- 隔离库副本 + 8011；生产库/8000 零写入
- commit/dist hash；Chrome 版本；测试数据（项目 id、行 id）

## 场景覆盖
| 页面 | 场景 | 结果 | 证据 |
|---|---|---|---|
| 需求分析 | 列表加载 | ✅ | screenshots/req-list.png |
| 测试点管理 | 批量生成（5 条） | ❌ P0 | screenshots/tp-batch.png / network.json |

## 缺陷
### DEF-1（P0）标题
- 现象/复现步骤/期望 vs 实际
- 证据（截图/请求/console）
- 根因（文件:行）
- 处置：前端已修（diff/commit）/ 仅报告
- 回归结果

## 未验证项
- 项 + 原因（成本/环境/需真实 LLM）

## 清理
- 8011/Chrome 已停止；临时数据未入库；证据目录已保留
```

---

## 9. 附录：已验证的三页只读冒烟脚本

保存为 `.tmp/e2e/smoke.mjs`，在仓库根执行 `node .tmp/e2e/smoke.mjs`（需 §2 的服务与 Chrome 已启动）。

```js
import { writeFileSync } from "node:fs";
const CDP = "http://127.0.0.1:9222";
const BASE = process.env.BASE_URL || "http://127.0.0.1:8011";
const OUT = process.env.OUT_DIR || ".tmp/e2e/shots";
const PAGES = [
  { name: "requirements", url: "/requirements?project_id=2", must: ["AI 需求分析", "需求"] },
  { name: "testpoints", url: "/testpoints?project_id=2", must: ["测试点管理", "批量生成功能用例"] },
  { name: "testcases", url: "/testcases?project_id=2&case_type=functional", must: ["测试用例管理", "导出 Excel"] },
];
const target = await (await fetch(`${CDP}/json/new?about:blank`, { method: "PUT" })).json();
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
let seq = 0; const pending = new Map();
let events = { exceptions: [], consoleErrors: [], badResponses: [] };
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) { const p = pending.get(msg.id); pending.delete(msg.id); msg.error ? p.reject(new Error(JSON.stringify(msg.error))) : p.resolve(msg.result); return; }
  if (msg.method === "Runtime.exceptionThrown") events.exceptions.push(msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text);
  if (msg.method === "Log.entryAdded" && msg.params.entry.level === "error") events.consoleErrors.push(msg.params.entry.text);
  if (msg.method === "Network.responseReceived" && msg.params.response.status >= 400) events.badResponses.push(`${msg.params.response.status} ${msg.params.response.url}`);
};
const send = (method, params = {}) => { const id = ++seq; ws.send(JSON.stringify({ id, method, params })); return new Promise((resolve, reject) => pending.set(id, { resolve, reject })); };
const evaluate = async (expression) => (await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result.value;
const waitFor = async (expr, timeoutMs = 15000) => { const t = Date.now(); while (Date.now() - t < timeoutMs) { if (await evaluate(expr)) return true; await new Promise((r) => setTimeout(r, 200)); } return false; };

await send("Page.enable"); await send("Runtime.enable"); await send("Log.enable"); await send("Network.enable");
await send("Network.setCacheDisabled", { cacheDisabled: true });
await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });

const results = [];
for (const page of PAGES) {
  events = { exceptions: [], consoleErrors: [], badResponses: [] };
  const started = Date.now();
  await send("Page.navigate", { url: BASE + page.url });
  const loaded = await waitFor(`document.querySelectorAll('.el-table__body tbody tr').length > 0`);
  await new Promise((r) => setTimeout(r, 800));
  const text = await evaluate("document.body.innerText");
  const shot = await send("Page.captureScreenshot", { format: "png" });
  writeFileSync(`${OUT}/${page.name}.png`, Buffer.from(shot.data, "base64"));
  results.push({
    page: page.name, url: page.url, loaded,
    rowCount: await evaluate(`document.querySelectorAll('.el-table__body tbody tr').length`),
    missingText: page.must.filter((t) => !text.includes(t)),
    ...events, ms: Date.now() - started,
  });
}
console.log(JSON.stringify(results, null, 2));
ws.close(); process.exit(0);
```

判定：三页 `loaded=true`、`missingText=[]`、`exceptions=[]`、`consoleErrors=[]`、`badResponses=[]` 才算只读冒烟通过；否则按 §6 定位。

---

## 10. 完成定义（DOD）

- [ ] 三页只读冒烟通过（§9）。
- [ ] 场景矩阵每项有结论：通过 / 失败 / 未验证（带原因）。
- [ ] 每个失败有截图 + 网络证据 + 复现步骤 + 归属判定。
- [ ] 缺陷按 P0/P1/P2 分级；前端修复附回归，后端缺陷只报。
- [ ] 报告落盘 `docs/test-reports/e2e/<ts>/`；结论明确「放行 / 有条件放行 / 阻塞」。
- [ ] 隔离实例与 Chrome 已停止，`.tmp/` 未入库，生产库零写入。

---

## 11. 已知坑（2026-12-03 实测，别再踩）

1. **Chrome 在 DSH 沙箱崩溃**：必须 `--no-sandbox --disable-gpu --disable-crash-reporter` + `HOME` 重定向；否则 GPU/sandbox 初始化失败退出。
2. **首次 60s+**：无头首次导航/截图慢，超时给足；第二次起 1s 级。
3. **缓存**：不禁缓存会加载旧 chunk，导致「修复没生效」或「复现了已修问题」的假结论。
4. **勾选竞态**：表格数据二次刷新会清空勾选；等 800ms 再勾，勾完确认「已选 N 条」。
5. **`@click="fn"` 陷阱**：方法名裸绑事件时 Vue 传 `MouseEvent`，若 `fn` 有参数会顶掉第一个参数（本次 P0：`test_point_ids` 变事件对象 → 422）。`npm run build` 现已内置 `check:handlers` 拦截，重构模板后先跑构建。
6. **LLM 生成**：真实调用慢且计费；UI 接线用拦截假 job 验，真实链路只跑 1 条。
7. **共用 dist**：前端修复重建后 8000/8011 刷新即生效，不要重启 8000；后端 8000 是用户生产实例，别动。
8. **单用户无鉴权**：不要按「多角色登录」设计用例；越权只测 UI 门禁绕过 + 监听地址。
9. **行内按钮不等于批量按钮**：批量按钮有 `:loading`，行内「生成用例」没有；本轮实测双击会发 2 个 job。已加 in-flight guard，回归时仍需按「双击只发 1 次」验证（B4 场景）。
10. **默认英文按钮**：Element Plus 未设 locale 时，未显式传文案的确认框会出现 `OK/Cancel`、分页 `20/page`。测确认框时按实际文案定位，并把它当产品一致性问题上报（本项目已全局 `zhCn`）。
11. **导出路径守卫**：`output` 越出 `storage` 会被 `_safe_output` 拦截，但端点未捕获 `ValueError`，当前返回 500（DEF-2）。测真实导出请用 `storage/exports/e2e-<ts>/` 子目录，验证后复制证据并删除，避免覆盖用户文件。
