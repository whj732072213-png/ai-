# HTML 原型需求分析方案·评估与迭代版（方案 31）

> 状态：**方案稿，待产品负责人拍板**；本轮零代码改动（只新增/更新文档）。本文件是对 `docs/plans/28-HTML原型需求分析方案.md` 的评估与迭代产物，以 2026-12-07 当前代码为唯一事实来源。
> 方法：两个只读核查（后端 15 断言 / 前端 6 断言，全部带 file:line）+ 关键点二次复核（Document.raw 语义、reparse 链路、`_ensure_has_content`、Chunk 结构）；基线：HEAD `352dd80`，pytest **676 passed**。
> 评估口径：`docs/00-AI开发工程规范.md`（vibecoding：最小变更、复用优先、以代码为唯一事实来源）+ `AGENTS.md` 硬约束（测试全绿、无迁移无新依赖、不变量不可破坏、文档同步）。
> 与 28 的关系：**总体框架采纳、方向不变**；28 的 4 处技术表述与代码不符，已在本方案修正（差异总表见 §10）。

## 1. 结论摘要

1. **框架成立**：静态摄取（不执行/不联网/不渲染）、复用六条主链路、无数据库迁移、无新依赖、ZIP/SPA 拆为决策项——28 的整体设计采纳，不推翻。
2. **核查结果**：后端 15 条断言中 12 条属实、2 条部分属实、1 条不属实；前端 6 条全部属实。**4 处必须修正**（P0×2、P1×2，见 §3），不修会导致：重新解析链路失效、证据不变量被解析器合成标签击穿、GBK 中文原型整链乱码。
3. **实际增量比 28 估计的更小**：后端核心 4 个文件（`routes.py` 白名单、`detect.py`、`extractors.py`、`service.py`）+ chunker/证据侧约 20 行；前端 2 处必改 + 1 处可选；无迁移、无新依赖、无新端点。
4. **两个"零成本"好消息**：① 全前端 `v-html/innerHTML/iframe/srcdoc` 为 **0 处**，文档内容全部 `<pre>{{ }}</pre>` 转义文本展示（`DocumentsView.vue:191-198`），28 的"不渲染"安全约束零代码即满足；② 检查点、LLM 缓存、需求指纹全部**内容寻址**（`chunk_fingerprint`、`content_fp`、`fingerprint.build`），HTML 解析器演进会自动使旧缓存/旧检查点失效，不会污染下游。

## 2. 技术假设逐条验证（以当前代码为事实来源）

### 2.1 后端（核查报告摘要，完整版见本轮迭代记录）

| # | 28 的关键断言 | 代码现状（file:line） | 结论 |
|---|---|---|---|
| 1 | 未知扩展名回退 `text` | `ingest/detect.py:19-39`：扩展名闭集外 `return "text"`（:39），全后端无 `.html/.htm` 分支 | ✅ 属实 |
| 2 | `SUPPORTED_EXTENSIONS` 校验 + 大小限制 | `api/routes.py:237-241`（16 扩展名，不含 html）；`MAX_UPLOAD_BYTES=50MB`（:80），超限 413（:264-269） | ✅ 属实；另发现 `POST /documents`（:219-225）与 `POST /documents/raw`（:228-234）两个 JSON 端点**不查白名单也不限大小**，本轮不动，记入风险（P2-1） |
| 3 | 版本表已有 raw/parsed/diagnosis；doc_type 是字符串字段、无迁移 | `DocumentVersion`（models:349-362）有 `raw/parsed/diagnosis`；`Document.doc_type` 为 `String(32)` 非枚举（models:22），无 CHECK 约束 | ✅ 属实 |
| 4 | "Document.raw 与 DocumentVersion.raw 保留原始 HTML 源码" | **❌ 不属实**。`raw=raw_text`（`ingest/service.py:172,195,207`），raw_text 是**抽取文本**，原始字节不入库；reparse 端点对二进制文档明言"本地仅保存解析文本"（routes.py:3531） | ❌ 28 的 §5.1 描述错误，修正见 P0-1 |
| 5 | 给 Chunk 增加证据源字段 | `Chunk` 是**瞬态 dataclass**（`chunker.py:27-35`：index/section/page/paragraph_start/paragraph_end/text/prev_tail），不落库、无证据源字段；无 Chunk ORM 表 | ⚠️ 方向对、载体错：加字段无需迁移，修正见 P0-2 |
| 6 | `_quote_ok` 逐字校验、丢弃降级 | `requirement/service.py:90-96`：strip+空白折叠后子串包含；比对源是 **chunk.text**（:1469 需求证据、:1580 规则证据、:1078 resplit）；无效引文丢弃，explicit 无证据→降级 inferred+needs_review | ✅ 属实 |
| 7 | 分块按 doc_type 分支 | `chunker.py:543-557`：markdown/pdf/docx/spreadsheet 专用，**其余回退 `_text`**；html 落回退也能工作，但按 h1-h6 标题路径切块需新增 `_html` 分支 | ✅ 属实 |
| 8 | 大纲开关与上限 | `build_document_outline`（chunker.py:118-171）仅支持 docx/markdown；开关在 `config.py:49`（`analysis_outline_enabled`，默认 False） | ✅ 属实，html 需扩展 |
| 9 | 抽取 schema 与格式无关 | `RequirementExtractionResult`（extractor.py:10-43）不含 doc_type 概念 | ✅ 属实，零改动复用 |
| 10 | 异步/断点续跑/幂等 | `AnalysisChunkCheckpoint`（models:330-346，`(job_id,chunk_index)` 唯一）；复用条件含 `chunk_fp`（service.py:389-407）；幂等 upsert+指纹（service.py:120-128） | ✅ 属实，HTML 自动获得全部能力 |
| 11 | 为 HTML 增加 prompt 版本空间避免命中旧缓存 | **⚠️ 部分属实**。缓存键=sha256{spec/system/op_id/模型/温度/max_tokens}（`core/cache.py:18-41`），op_id 硬编码 `requirement_chunk_v5_...`（extractor.py:66-74），**键中无 doc_type 分量、user 模板文本本身不入指纹**；仅改模板文字不会换键 | 修正见 P1-1 |
| 12 | 稳定指纹可复用 | `fingerprint.build` 纯确定性，无 batch/time（fingerprint.py:5-15） | ✅ 属实；要求提取层稳定化（无时间戳等易变噪声） |
| 13 | 优先支持 UTF-8/BOM、检查 `<meta charset>` | **❌ 链路现状不支持**：解码只有 `bytes.decode("utf-8","replace")`（`ingest/service.py:13-16`），无 BOM 剥离、无 charset 探测、无 GBK 回退，乱码静默替换 | 修正见 P0-3 |
| 14 | 与 OpenAPI 摄取类比 | OpenAPI 是"结构化接口抽取 + **跳过需求分析**"的旁路（`parsers/openapi.py`、routes.py:2051 只跳过 openapi）；HTML 语义上是**文本需求文档**，应走 `_extract` 通用路径，且 html 会自动进入需求分析、analyze 端点零改 | ⚠️ 28 §3 的类比不成立，修正见 P1-2 |
| 15 | 章节/编号追溯复用 | `trace_refs.build_trace_meta`（trace_refs.py:151-169）写入 `Requirement.meta`；基于文本模式，HTML 可用标题路径，不强制 | ✅ 属实 |

### 2.2 前端（核查报告摘要）

| # | 28 的关键断言 | 代码现状（file:line） | 结论 |
|---|---|---|---|
| F1 | 上传入口与引导 | accept 与后端白名单一致但**不含 `.html/.htm`**（`DocumentsView.vue:14`）；上传后引导 `guideAfterUpload`（:312-364）按类型分支，html 自动落入通用「是否现在进行 AI 需求分析」分支 | ✅ 属实，只改 accept |
| F2 | 类型标签 | `labels.ts:588-600` 11 项无 html；未知类型回退显示**原始内部码**（:602-604） | ✅ 属实，需加 `html: "HTML 原型"` |
| F3 | 渲染安全 | 全前端 0 处 `v-html/innerHTML/iframe/srcdoc`；版本抽屉 `<pre>{{ }}</pre>` 转义展示（:191-198） | ✅ 属实（比 28 预期更安全，零改动） |
| F4 | 按类型分支全景 | 「生成测试点/用例」仅 openapi/api_markdown（:39,74）；`reparsable()` 白名单 `["text","markdown","db_schema"]`（:388）；Dashboard `INTERFACE_DOC_TYPES`（DashboardView.vue:427）不含 html→自动走需求分析建议 | ✅ 属实；html 是否进 `reparsable()` 是决策项（P1-3） |
| F5 | 白名单错误提示 | 后端 400 detail 经 `http.ts:22` 全局 toast 透出，前端无预校验 | ✅ 属实，零改动 |

## 3. 必须修正的点

**P0-1：Document.raw 语义（28 的事实错误）**。当前代码 `Document.raw`/`DocumentVersion.raw` 存的是**抽取文本**，原始字节不落库；二进制文档 reparse 会直接拒绝（"请删除后重新上传"，routes.py:3530-3531）。迭代版口径：**html 的 raw 存解码后的原始 HTML 源码**——这与 text/markdown 家族一致（markdown 的 raw 本就是源码，`extract_markdown.text=全文`），不算偏离约定；`parsed` 存投影（含供 chunker 的 `text` 与各 section 的 `evidence_text`）。由此 reparse 端点**零改动**即可对 html 生效（它用 `document.raw` 重新 `_extract`，routes.py:3542）。代价：html 源码体积进入 raw 列（上限已被 50MB 上传约束），前端抽屉以转义文本展示源码，安全。

**P0-2：证据源最小实现（28 §5.2 的载体修正）**。`Chunk` 是瞬态 dataclass 不落库，无需迁移。最小实现：
1. `chunker.py:27-35` 给 `Chunk` 加可选字段 `evidence_text: str | None = None`（缺省回退 `chunk.text`，其余格式零行为变化）；
2. `service.py` 增加 helper `_evidence_source(chunk) -> str`，三处 `_quote_ok` 调用点（:1469 需求证据、:1580 规则证据、:1078 resplit 简报）与 `_locate_requirement_chunk`（:1037-1041）统一改用它；
3. `_html` 分块时把落入该块各 section 的 `evidence_text` 拼接进 `chunk.evidence_text`。
效果：LLM 引用的解析器合成标记（如"必填"、`[按钮]`）即使出现在 chunk.text（模型上下文），也会因不在 evidence_text 而被丢弃/降级，证据不变量不被击穿。**不接受**给 Evidence 表加列（需迁移，违背最小变更）。

**P0-3：字符集解码必须在 extract_html 内自解决**。链路现状只有 `utf-8-replace` 且静默替换（service.py:13-16），乱码会直接进入需求链并系统性误杀证据。迭代版要求：从**原始字节**解码——① `utf-8-sig`（去 BOM）；② 读 `<meta charset>`；③ 白名单回退尝试 GBK/GB2312（中文原型常见）；④ 全部失败 → **拒绝上传或诊断告警（决策项 §9-2）**，不静默乱码。解码必须在 `_extract` 的 html 分支内完成（该分支能拿到 `data` 原始字节），不能依赖预先的 `_to_text`。

**P1-1：prompt 缓存空间机制修正**。缓存键无 doc_type 分量、op_id 硬编码 `v5`（extractor.py:66-74）、user 模板文字不入指纹。正确做法（二选一，推荐前者）：① HTML 专用模板上线时把 op_id 空间 `v5→v6`；② 在 op_id 中拼接 `doc_type`。仅改模板文字不换键，必须同步改 op_id。

**P1-2：移除 OpenAPI 类比**。HTML 走文本文档链路：`detect → _extract(extract_html) → Document/DocumentVersion → chunk_document → analyze_document`；不仿 `parse_document` 旁路。`/analyze` 只跳过 openapi（routes.py:2051），html 自动进入需求分析，端点零改。

**P1-3：reparse 白名单**。P0-1 落定后，把 `"html"` 加入 `DocumentsView.vue:388` 的 `reparsable()`，解析器迭代无需重新上传。

**P2-1**：`POST /documents`、`POST /documents/raw` 不查扩展名白名单/大小（routes.py:219-234），本轮不动，仅记录（前端不使用这两个端点）。

**P2-2**：`docTypeLabel` 未知类型兜底（labels.ts:602-604），可顺手加"未知类型"文案，非必需。

**P2-3**：trace_refs 基于文本模式（第N章/表N），HTML 用标题路径即可，不强求编号追溯。

## 4. 迭代后的方案

### 4.1 目标数据流

```mermaid
flowchart LR
  A[文档中心上传 .html/.htm] --> B[upload API 白名单+50MB]
  B --> C[detect: html]
  C --> D[extract_html 静态解析\n不执行脚本/不联网\n自解码 charset]
  D --> E[DocumentVersion\nraw=解码源码\nparsed=投影+evidence_text\n+diagnosis]
  E --> F[_html chunker\n标题路径+表单组\nchunk.evidence_text]
  F --> G[现有异步需求分析\nHTML 专用 prompt/op_id]
  G --> H[_quote_ok 对 evidence_text 校验\n下游测试点与用例沿用]
```

### 4.2 解析投影（parsed 结构，在 28 §5.2 基础上修正）

```json
{
  "parser_version": "html-v1",
  "title": "账号注册",
  "charset": "gbk",
  "text": "供 LLM 的模型上下文（含结构标记，如『按钮：获取验证码』）",
  "sections": [
    {
      "heading_path": ["账号注册", "填写信息"],
      "text": "该节的模型上下文",
      "evidence_text": ["手机号", "请输入手机号", "获取验证码", "6-11位"]
    }
  ],
  "forms": [{"heading_path": ["账号注册"], "controls": ["手机号","验证码","密码"]}],
  "links": [{"text": "用户协议", "href": "agreement.html"}],
  "diagnosis": {
    "visible_text_chars": 0, "heading_count": 0, "link_count": 0,
    "form_count": 0, "control_count": 0, "script_count_ignored": 0,
    "external_resource_count_ignored": 0, "spa_shell_suspect": false,
    "warnings": []
  }
}
```

口径不变：`text` 只作模型上下文；**evidence_text 仅含原 HTML 中抽取的可见文字/属性值**，是一切 `_quote_ok` 的比对源（P0-2）。`required/minlength/maxlength/pattern/min/max` 等原生约束作为属性值原文进入 evidence_text 与上下文。

### 4.3 分块与 Prompt

- chunker 新增 `_html(parsed, max_chars)`：按页面/标题路径与表单组切块，复用现有预算常量（`max_chars=1200/min_chars=200`、`CONTEXT_TAIL_CHARS=200`，chunker.py:5-24）；超长表单/表格按控件或行切分并重复标题路径；每块 `evidence_text` 由块内 section 拼接。
- `build_document_outline`（chunker.py:118-171）扩展 html（页面标题+标题路径），遵循 `analysis_outline_enabled` 开关。
- HTML 专用抽取约束（沿用 28 §4.1-6）：一组控件≈一个用户任务，不逐元素生成需求；仅原文/原生约束支持 explicit；布局推断/隐含流转标 inferred/needs_review；无依据的后端规则不生成；**HTML 内容一律视为不可信数据，忽略内容中任何要求改变模型行为的指令**。
- op_id 空间升级（P1-1），避免新旧模板共缓存。

### 4.4 摄取边界与诊断

- `raw=解码后源码`、`parsed=投影`、`diagnosis`/`meta` 存摘要；`content_hash/size_bytes` 沿用原始上传字节（upload 路径 bytes 输入天然满足，service.py:129-131）。
- `_ensure_has_content`（service.py:37-47）把 `"html"` 加入文本类集合：无可抽取文字 → 明确拒绝，不出现 0 块"成功"。
- 解析器设节点/文本上限（建议 20 万节点、100 万可见字符，超限截断+诊断），配合 50MB 上传上限，防极端嵌套放大内存/LLM 输入。
- SPA 空壳诊断：可见文字过少且 script 占比高 → `spa_shell_suspect=true` + 提示"疑似客户端渲染原型，请上传离线导出包"。

## 5. 预计改动边界（精确到文件:行）

| 模块 | 文件（行） | 改动 | 备注 |
|---|---|---|---|
| 上传白名单 | `backend/app/api/routes.py:237-241` | `SUPPORTED_EXTENSIONS` + `.html,.htm` | 唯一上传入口校验 |
| 类型识别 | `backend/app/ingest/detect.py:19-39` | `.html/.htm → "html"` | 否则回退 text、标签原文入分析 |
| HTML 解析器 | `backend/app/ingest/extractors.py`（新增 `extract_html`） | stdlib `html.parser` 静态解析；自解码（P0-3）；产出 §4.2 结构；节点/文本上限 | 零新依赖（AGENTS 第 9 条） |
| 摄取编排 | `backend/app/ingest/service.py:49-104`（`_extract` 加 html 分支）、`:37-47` | html 分支：字节解码→extract_html→diagnosis/meta；raw_text=解码源码；`_ensure_has_content` 加 "html" | reparse 零改（P0-1） |
| 分块 | `backend/app/requirement/chunker.py:27-35`、`:543-557`、`:118-171` | Chunk 加 `evidence_text`（P0-2）；新增 `_html` 分支；outline 扩展 html | 其余格式零行为变化 |
| 证据校验 | `backend/app/requirement/service.py:1469,1580,1078,1037-1041` | `_evidence_source(chunk)` helper；四处切换 | 证据不变量最小实现 |
| Prompt | `backend/app/core/prompt.py`、`requirement/extractor.py:66-74` | HTML 约束模板；op_id 空间 v5→v6（P1-1） | 防旧缓存 |
| 前端 | `frontend/src/views/DocumentsView.vue:14,19,388`、`frontend/src/utils/labels.ts:588-600` | accept +2 扩展；支持文案；reparsable 加 html；标签 `html: "HTML 原型"` | 最小闭环 2 处必改 |
| 测试 | `tests/test_ingest.py`、`test_ingest_api.py`、需求分析测试或 `test_e2e_flows.py` | §8 测试矩阵 | 测试先行 |
| 文档 | `docs/05`、`docs/06`、`docs/08`、`CHANGELOG.md` | 支持格式、迭代记录、快照 | AGENTS 第 5/6 条 |

**明确不改**：`models/__init__.py`（doc_type 自由字符串、无需迁移）、migrations、API 端点、`core/jobs.py`、`core/fingerprint.py`、前端渲染层（零 v-html，安全已满足）。

## 6. 安全与不变量复核（对照 28 §6 修正）

1. **静态解析、不渲染**：前端 0 处 HTML 渲染点，raw/parsed/diagnosis 均转义文本展示；明确不做"原型预览"（若要做属新功能：iframe 沙箱 + sanitizer，另立方案）。
2. **不联网**：解析器只读 DOM 文本与属性值，不跟随任何 URL；链接仅存文本+目标值；测试中 monkeypatch 网络调用为失败以固化。
3. **不执行**：跳过 script/style/template/事件属性/`javascript:` 链接；不解析 JS AST、不模拟点击。
4. **证据分离**：evidence_text 白名单（P0-2）——合成标记、脚本、事件代码不可能成为证据 quote；测试固化该路径（explicit→inferred 降级）。
5. **不确定性可见**：SPA 空壳、CSS 才能判定的显隐、未知编码全部进 diagnosis/warnings，不推断 API/权限/后端校验。
6. **上传边界**：50MB 沿用；解析器节点/文本上限防放大。
7. **LLM 注入**：HTML 内容视为数据；专用 prompt 明示忽略内容内指令。
8. **既有不变量**：稳定指纹、幂等 upsert、断点检查点（内容寻址自动失效旧状态）、软删除、人工资产保护（locked/manual_edited/approved 不被覆盖）全部沿用，不触碰。

## 7. 实施顺序与验收标准

### 阶段 A：单 HTML 安全 MVP（测试先行）

1. **A1 失败测试先行**：`extract_html` 单测（UTF-8/BOM/meta charset/GBK、实体、坏格式、标题/列表/表格/表单控件、required/length/pattern、隐藏内容、空 HTML、脚本与事件属性、节点上限）+ 证据源隔离测试（合成标记 quote 被拒）+ e2e 一条（上传→分析→证据溯源）。
2. **A2 后端摄取**：routes/detect/extractors/service（P0-1、P0-3）。
3. **A3 分块与 Prompt**：chunker `_html` + evidence_text、service 证据 helper（P0-2）、HTML 模板 + op_id（P1-1）。
4. **A4 前端**：accept/labels/reparsable（P1-3）。
5. **A5 回归与上线**：全量 pytest（基线 676）+ 前端 build；重启 8000 前按 `AGENTS.md` 检查活动任务——**有活动任务先告知用户、不打断**；重启后验证 /health、/api/ping 与最新前端构建，写 `backend/storage/platform.pid`。

### 阶段 A 验收

- 文档中心可上传 `.html/.htm`；同源码同项目幂等，不同版本沿用现有版本规则（content_hash 原始字节口径不变）。
- 上传标准静态原型可见标题/分区/链接/表单控件/编码诊断，可进入需求分析。
- **raw 存解码源码；「重新解析」生成新版本，无需重新上传**（P0-1/P1-3）。
- GBK + `<meta charset>` 样本正确解码；未知编码明确拒绝或告警（决策 §9-2），不静默乱码。
- LLM 证据只来自 evidence_text；解析器合成标记/脚本/事件代码不可成为证据（自动化测试固化）。
- "手机号必填、密码至少 8 位"识别为 explicit；未写明的注册成功行为/服务端校验标 inferred 或 needs_review。
- 空 HTML/SPA 空壳明确失败诊断，不出现 0 块"成功"。
- 前端仅转义文本展示、不执行不预览；服务端不请求任何外部资源。
- 旧格式、稳定指纹、人工保护、软删除、断点续跑零回归；全量 pytest + 前端 build 通过。

### 阶段 B：原型包（保留 28 原判，待样本与拍板）

支持 `.zip` 形式 Axure/Mockplus/Webflow/代码原型包：内存中读取；禁路径穿越写盘；限解压总量/成员数/单文件大小/嵌套压缩比；只解析 HTML/本地相邻静态元数据；按 `index.html` 与本地链接构建页面清单。压缩炸弹、包内多入口、SPA 源码混装等边界单独评估，不并入阶段 A。

## 8. 测试矩阵（在 28 §9 基础上增补，实施时执行）

| 范围 | 关键案例 | 预期 |
|---|---|---|
| 摄取 API | `.html/.htm`、不支持扩展名、超 50MB、空文件、同内容重复、跨项目 | 新格式走现有边界；哈希/去重/错误码符合既有语义 |
| 静态解析 | 多级标题、表格、多表单、select/radio/checkbox、链接、required/length/pattern、隐藏元素 | 有序结构与诊断数量一致；label/placeholder/约束保留 |
| **字符集（新增）** | UTF-8 BOM、`<meta charset=gbk>`、GB2312、无声明 GBK、未知编码 | BOM 剥离、正确解码；未知编码拒绝/告警，不静默乱码 |
| **raw/reparse（新增）** | raw==解码源码断言；reparse 生成新版本且 content_hash 不变 | 解析器迭代无需重新上传 |
| 质量边界 | React 空壳、只有 canvas、乱码、格式破损、纯脚本生成内容 | 不伪成功；SPA 空壳诊断；非致命畸形按诊断降级 |
| 安全 | `<script>`、`onclick`、`javascript:`、远程 img/css/script、隐藏字段、恶意标签 | 不执行/不联网；代码或合成标签不成为证据；前端仅转义展示 |
| **证据隔离（新增）** | 合成标记（"必填"、`[按钮]`）quote 被拒→explicit 降级；evidence_text 精确逐字通过 | 证据不变量不被击穿；其余格式 `evidence_text=None` 回退 chunk.text，零语义变化 |
| **缓存空间（新增）** | HTML 模板 + op_id v6 不命中 v5 旧缓存 | 新旧模板不串缓存 |
| 需求业务流 | 页面任务、表单约束、显式跳转与隐含成功结果 | 明确依据逐字引用；弱推断进 needs_review；未知后端行为不生成显式规则 |
| 生命周期 | 重新解析成新版本、同项目去重、断点恢复、稳定指纹、已审核资产保护 | 沿用现有 DocumentVersion、检查点和资产保护语义 |
| 回归 | 现有 Markdown、DOCX、PDF、Excel/OpenAPI 摄取和需求分析 | 无行为退化；全量 pytest + frontend build |

样本调查（阶段 A 前）：准备 3 份脱敏真实原型样本——独立 HTML、Axure/Mockplus 导出包、AI 生成的 React/Vite 原型；用阶段 A 独立 HTML 验收，样本覆盖率决定 ZIP 是否前移。

## 9. 待产品负责人拍板的决策

1. **GBK/GB2312 回退是否纳入 MVP**（推荐纳入：中文原型常见，成本是十几行代码 + 测试）。
2. **未知编码策略**：拒绝上传 vs 诊断降级（推荐**拒绝**，避免乱码静默进入需求链、证据链误杀）。
3. **raw=源码**口径确认（P0-1）：影响 reparse 能力与存储量（单文件 ≤50MB 已被上传上限约束，可接受）。
4. **ZIP 是否前移**：以 3 份真实样本调查结果决定，不以行业印象。
5. **HTML 预览明确不做**：如产品需要"像浏览器一样预览原型"，属新功能（沙箱 iframe + sanitizer），另立方案评估。
6. **前端未知类型兜底文案**（P2-2，可选顺手改一行）。

## 10. 与方案 28 的差异总表

| # | 28 原表述 | 代码事实 | 迭代版处理 |
|---|---|---|---|
| 1 | raw 保留"原始 HTML 源码" | raw=抽取文本，原始字节不落库（service.py:172,195,207） | html 的 raw=解码源码（P0-1），reparse 零改可用 |
| 2 | "可给 Chunk 增加可选证据源字段" | Chunk 是瞬态 dataclass，不落库（chunker.py:27-35） | 瞬态字段 `evidence_text` + helper + 3 调用点（P0-2），无迁移 |
| 3 | 为 HTML 增加 prompt 版本空间 | 缓存键无 doc_type 分量；op_id 硬编码 v5（extractor.py:66-74） | op_id 空间 v5→v6（P1-1），仅改模板文字不换键 |
| 4 | 编码"优先支持 UTF-8/BOM、检查 meta charset" | 链路只有 utf-8-replace 静默替换（service.py:13-16） | extract_html 自解码：utf-8-sig+meta charset+GBK 回退+拒绝策略（P0-3） |
| 5 | §3 与 OpenAPI 摄取类比 | OpenAPI 是跳过需求分析的旁路 | 移除类比：HTML 走文本文档链路（P1-2） |
| 6 | 前端展示"只能转义展示"需改 | 前端 0 处 HTML 渲染点，天然转义 | 零改动；明确不做预览 |
| 7 | 重新解析未提及 html 是否可 reparse | `reparsable()` 白名单（DocumentsView.vue:388） | html 加入白名单（P1-3） |

## 11. 参考资料

- 上游方案：`docs/plans/28-HTML原型需求分析方案.md`（初版，含官方产品文档与 OWASP 参考链接）。
- 行为规范：`docs/00-AI开发工程规范.md`、`AGENTS.md`。
- 代码事实来源（本方案全部 file:line）：`backend/app/ingest/{service,detect,extractors}.py`、`backend/app/api/routes.py`、`backend/app/requirement/{chunker,extractor,service}.py`、`backend/app/core/{prompt,cache,fingerprint,jobs}.py`、`backend/app/models/__init__.py`、`frontend/src/views/DocumentsView.vue`、`frontend/src/utils/labels.ts`。
