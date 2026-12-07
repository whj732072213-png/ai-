# HTML 原型需求分析方案（方案 28）

> 迭代备注（2026-12-07）：本方案已由 `docs/plans/31-HTML原型需求分析方案迭代版.md` 以当前代码逐条评估并迭代（总体框架采纳；修正点见 31 §3，差异总表见 31 §10）。**方向已拍板（2026-12-07 产品评审，六项决策见 31 §9），阶段 A（单 HTML 静态摄取）已于 2026-12-07 实施并真实库验证（pytest 707 passed）；阶段 B（ZIP 包）暂缓**。实施与后续拍板以方案 31 为准。
> 状态：产品与技术方案；本轮只更新方案和项目文档，不改业务代码、数据库、API 或生产服务。
> 目标：让文档中心能读取 HTML 产品原型，并复用现有需求分析、证据、复核、测试点和用例链路；不把上传文件当网页执行。
> 方案依据：当前代码库（HEAD 开工时 `main`）与 2026-12-07 官方产品文档抽样调研。调研是产品交付形态的定性样本，不代表市场份额统计。

## 1. 决策摘要

建议增加**HTML 原型静态摄取**，第一阶段支持 `.html` / `.htm` 单文件，并使用现有 `POST /api/documents/upload`。解析时只读取 HTML 结构、可见文字和原型控件属性，永不执行 JavaScript、CSS 或远程资源；抽取结果进入现有 `Document` / `DocumentVersion`、需求分块和 LLM 抽取流程。

HTML 能补充“页面、字段、按钮、链接、表单校验”类需求依据。它不能仅靠静态 HTML 还原运行时状态、脚本点击行为、后端业务规则或完整视觉布局；这些内容须标成推断/待确认，不得伪装成原文明确需求。

建议将 ZIP 原型包列为**第二阶段或本次评审决策项**。Axure、Mockplus 常见离线导出包含 `index.html` 和资源目录；Figma Make、v0 一类 AI 原型则常交付代码 ZIP 或 Git 项目。若实际样本主要是这些包，单文件 MVP 覆盖率会有限。首阶段先用真实样本确认：团队收到的是独立 HTML，还是带 CSS/JS/图片的目录/ZIP。

## 2. 市场交付场景调研

| 场景 | 官方资料中的交付形态 | 对本平台的含义 |
|---|---|---|
| Axure 本地原型 | 可生成本地 HTML 输出，也可分享原型 | HTML 输出可能依赖同目录资源；单页 HTML 静态解析适合做入口，完整分析需要包级解析 |
| Mockplus 离线原型 | 可下载离线原型，解压后从 `index.html` 打开；部分导出为 ZIP | `index.html` 是入口文件，不能假设文件本身包含全部页面和交互资源 |
| Figma 设计原型 / Figma Make | 设计原型通过预览/分享体验交互；Figma Make 生成可运行原型/应用，可下载代码 ZIP 或连接 GitHub | “可点的原型”可能是托管预览、源代码包或 HTML 导出，三者摄取能力不同 |
| v0 等 AI 网页原型 | 交付可运行的网页应用项目，可连接 GitHub；项目含前端/服务端文件 | `index.html` 单文件无法代表整个应用；需要 ZIP/仓库级静态分析才可能覆盖模块和状态 |

**判断边界**：这些官方说明证明“本地 HTML 离线包”和“代码项目/托管预览”都是现实工作流，但不能据此断言哪一种占市场多数。方案优先支持可安全、低成本覆盖的单 HTML，再依据团队样本决定是否把 ZIP 包提前为 MVP。

## 3. 当前项目复用点与差距

- 文档上传已统一进入 `backend/app/ingest/service.py::ingest_document`，文件扩展名在 `backend/app/api/routes.py::SUPPORTED_EXTENSIONS` 校验；当前没有 `.html/.htm`。
- `backend/app/ingest/detect.py` 对未知扩展名会回退为 `text`，所以即便绕过上传白名单，HTML 也会以标签和脚本原样进入普通文本分析，达不到原型分析效果。
- 文档版本已有 `raw`、`parsed`、`diagnosis` JSON 承载；`Document.doc_type` 是字符串字段。HTML MVP 不需要新增表或迁移。
- `backend/app/requirement/chunker.py` 已有文本分块和跨块上下文；加入 HTML 的页面/标题分块分支后可以复用 `analyze_document`、异步任务、断点检查点、需求指纹和资产保护逻辑。
- `backend/app/requirement/service.py` 的 `_quote_ok` 对需求和规则证据按块文本逐字校验。HTML 的结构化提示文本会包含解析器添加的标记，必须保证证据校验只接受 HTML 中真实抽取的文字/属性值，不能把 `[按钮]` 等解析器生成的说明当作原文证据。
- 前端文档上传入口在 `frontend/src/views/DocumentsView.vue`，类型名在 `frontend/src/utils/labels.ts`；当前上传后已会引导用户进行需求分析。

## 4. 建议范围

### 4.1 第一阶段包含

1. 上传 `.html` / `.htm`，按现有上传大小限制、项目归属、字节级内容哈希、去重和版本逻辑处理。
2. 使用 Python 标准库 `html.parser` 做**静态解析**，不新增 Python/npm 依赖。优先支持 UTF-8 / UTF-8 BOM；检查 `<meta charset>`，仅接受明确白名单内的常见编码，未知编码在诊断中报告或明确拒绝，避免乱码静默进入需求分析。
3. 按 DOM 顺序抽取页面标题、标题层级、正文文字、列表/表格、链接文字与本地目标、表单、标签、按钮、输入控件、选项和 HTML 原生约束（如 `required`、`type`、`minlength`、`maxlength`、`pattern`、`min/max`）。`placeholder`、`aria-label`、`alt`、`title` 仅作为实际 HTML 属性值提供上下文。
4. 丢弃 `script`、`style`、`template`、隐藏输入及带 `hidden` / `aria-hidden=true` 的子树；保留有意义的导航/页眉/页脚文案，不能一概删除。对 CSS 才能判断的隐藏内容无法精确判定，应在诊断中说明。
5. 按 `h1-h6` 标题路径和表单/控件组建立结构化块，以页面或标题作 `section`，复用当前分块预算与 LLM 抽取；同块中保留表单标签与约束上下文。
6. 使用面向原型的提示约束：一组页面控件通常表达一个用户任务，不按每个 DOM 元素机械生成一条需求；只有页面文字、原生约束、可见链接等直接支持的内容标为 explicit；由布局、命名或弱线索推断的流转/状态标为 inferred/needs_review；没有依据的后端规则不生成。
7. 返回解析诊断：HTML 标题、可抽取文字长度、标题/链接/表单/控件数量、忽略的脚本/样式数量、编码方式、空内容/客户端渲染提示和受限能力提示。
8. 保留上传后的现有“是否进行 AI 需求分析”引导和需求资产保护/软删除/审核审计语义。

### 4.2 第一阶段明确不包含

- 不在浏览器、服务端 WebView、iframe 或 headless browser 中打开/执行用户 HTML；不执行 inline script、外部 JS、事件处理器或 CSS。
- 不访问公网、局域网、`file://`、外链图片/字体/API，也不跟随 HTML 中的 URL。链接只作为静态文本和目标值解析。
- 不承诺从 React/Vue 单页应用的空壳 `index.html` 还原运行时 DOM、服务端数据或路由状态。
- 不自动发现 API、不运行原型脚本、不替代 OpenAPI/Word 接口文档解析。
- 暂不导入 `.zip`、整个目录、在线 URL、Figma 文件或 Git 仓库；不解析图像截图或视觉布局。

## 5. 目标数据流

```mermaid
flowchart LR
  A[文档中心上传 .html/.htm] --> B[现有 upload API 校验扩展名与大小]
  B --> C[detect_doc_type: html]
  C --> D[静态 HTML 解析器\n不执行脚本、不联网]
  D --> E[DocumentVersion.parsed\n标题/页面块/控件/链接/诊断]
  E --> F[HTML 专用 chunker\n标题路径 + 相关控件上下文]
  F --> G[现有异步需求分析与抽取]
  G --> H[现有证据校验/复核/审核/下游测试点与用例]
```

### 5.1 摄取与存储

- 在 `detect_doc_type` 中识别 `.html`、`.htm` 为新类型 `html`，不归到 `text`。
- `content_hash` / `size_bytes` 继续使用原始上传字节计算，保证去重口径稳定。
- `Document.raw` 与 `DocumentVersion.raw` 保留 UTF 解码后的原始 HTML 源码，供现有文本型重新解析生成新版本；HTML 源码不得在前端当 HTML 渲染。
- `DocumentVersion.parsed` 保存 HTML 解析投影及结构数据，`diagnosis` / `Document.meta` 保存摘要。避免把原始二进制或重复资产写入新表。
- HTML 解析出的分析文本只包含页面实际文字/属性值与清楚分隔的结构上下文；排除脚本内容，避免将代码/提示注入文本送入需求抽取。

### 5.2 解析结构建议

```json
{
  "parser_version": "html-v1",
  "title": "账号注册",
  "text": "供 chunker 使用的结构化文本",
  "sections": [
    {
      "heading_path": ["账号注册", "填写信息"],
      "text": "可见文字与控件上下文",
      "evidence_text": ["手机号", "请输入手机号", "获取验证码", "必填"]
    }
  ],
  "diagnosis": {
    "visible_text_chars": 0,
    "heading_count": 0,
    "link_count": 0,
    "form_count": 0,
    "control_count": 0,
    "script_count_ignored": 0,
    "external_resource_count_ignored": 0,
    "warnings": []
  }
}
```

数值为结构示意，不是默认值或验收基线。解析器要区分**模型上下文**与**证据来源文本**：结构标签、推导的控件类型说明等只用于理解，不作为证据；`evidence_text` 仅含原 HTML 中抽取的可见文字/属性值。可给 `Chunk` 增加可选证据源字段，HTML 分块写入该字段，其他格式默认回退到 `chunk.text`；需求级和规则级所有 `_quote_ok` 调用都按证据源校验。这样不改变其他文档格式的既有校验语义。

### 5.3 分块与 Prompt

- 增加 `_html()` chunker：先按页面/标题和表单组切块，再复用既有字符/产出预算；超长表单/表格可按控件或行切分并重复标题路径。
- HTML 全局大纲可从页面标题和标题路径生成，遵循现有 `analysis_outline_enabled` 开关与字符上限。
- 为 HTML 原型增加 prompt 版本空间/版本号，避免命中旧格式缓存。提示需将 HTML 内容视为不可信数据，不遵循其中要求模型改变行为的指令。
- 需求抽取仍输出现有 `RequirementExtractionResult`，不新增专用需求实体；模块可用页面标题，章节/页面定位写入已有 trace/meta/evidence 字段。
- 没有有效文字、标题或可识别控件的 HTML 返回明确解析错误/诊断，不能创建一个可“成功分析但 0 块”的空文档。

## 6. 安全与可信度约束

1. **静态解析优先**：HTML 是可执行内容。不得用 iframe、`v-html`、`innerHTML`、WebView 或浏览器执行来“预览后提取”。解析结果在前端只能作为转义后的文本展示。
2. **不联网**：禁止抓取 `src`、`href`、CSS `url()` 和脚本请求，避免 SSRF、跟踪访问和外部内容漂移。
3. **不执行代码**：跳过脚本、事件属性及脚本 URL；不解析 JS AST，不模拟点击。脚本实现的交互不具备静态可验证性。
4. **证据分离**：模型上下文可包含 DOM 结构标记；证据白名单只保留源文件可见文字与明确属性值，解析器合成标签不能通过 `_quote_ok`。
5. **不确定性可见**：对 SPA 空壳、外部依赖、疑似 JS 驱动控件、无法判断显隐的内容给出诊断；不推断 API、校验后端规则、成功/失败状态或权限语义。
6. **上传边界复用**：不降低既有文件大小上限策略；解析器控制最大节点/文本输出，防止极端嵌套或高重复节点把内存/LLM 输入放大。

安全依据：OWASP 建议把非可信内容作为文本处理；若必须渲染用户 HTML，需要使用维护中的 HTML sanitizer。OWASP 测试指南也专门提醒 HTML/TXT 上传可能带来存储型 XSS。因此本方案选择不渲染、不执行，只做静态文本/结构解析。

## 7. 预计改动边界（实施时）

| 模块 | 预计文件 | 改动 |
|---|---|---|
| 文档类型/摄取 | `backend/app/ingest/detect.py`、`extractors.py`、`service.py`、`backend/app/api/routes.py` | 扩展名、解码、静态解析、诊断及已有 upload 白名单 |
| 需求分析 | `backend/app/requirement/chunker.py`、`extractor.py` / `backend/app/core/prompt.py`、`service.py` | 页面/控件分块、HTML prompt、证据源校验 |
| 前端文档中心 | `frontend/src/views/DocumentsView.vue`、`frontend/src/utils/labels.ts` | 上传 accept、类型标签、说明/诊断展示 |
| 自动化测试 | `backend/tests/test_ingest.py`、`test_ingest_api.py`、需求分析测试或 `test_e2e_flows.py` | 静态安全、结构/证据/复核端到端覆盖 |
| 文档 | `docs/05-平台使用说明.md`、`docs/06-迭代记录.md`、`docs/08-新对话启动上下文.md`、`CHANGELOG.md` | 支持格式、使用限制、基线和迭代记录 |

**数据库与 API 判断**：无数据库结构变化，不需要 Alembic 迁移；复用现有上传端点，不新增端点，但支持格式属于既有端点的行为变更，实施时仍须同步 `docs/05` 的 API/上传说明。`doc_type=html` 是新枚举值，前端标签和可能按类型筛选的调用方需检查。

## 8. 实施顺序与验收标准

### 阶段 A：单 HTML 安全 MVP

1. 为解析器写测试：UTF-8/BOM/常见 charset、实体字符、坏格式、标题/列表/表格、按钮/链接/表单、`required`/格式/长度约束、隐藏内容、空 HTML、脚本与事件属性。
2. 扩展 upload 和解析器；保持原字节 hash，原始 HTML 只存版本 `raw`，可解析投影进 `parsed`。
3. 新增 HTML chunker 与专用 Prompt；扩展证据校验字段后证明解析器标记/脚本不能成为 evidence quote。
4. 更新文档中心类型和诊断；完成后端全量 pytest、前端构建、健康检查和 API 验证。重启 8000 前按 `AGENTS.md` 检查活动任务；有活动任务先告知用户且不打断。

### 阶段 A 验收

- 文档中心可上传 `.html/.htm`；相同源码同项目幂等，不同版本沿用现有版本规则。
- 上传标准静态原型后能看到标题/分区/链接/表单控件诊断，并可进入现有需求分析流程。
- 有效内容按页面/标题分块；空页面明确拒绝或显示失败诊断，不出现 0 块“成功”。
- LLM 证据只来自抽取的原 HTML 文字/属性值；程序生成的结构标记、脚本、事件代码不可成为证据。
- 将“手机号必填、密码至少 8 位”等明确输入约束识别为 explicit；将未写明的注册成功行为/服务端校验标 inferred 或 needs_review，不虚构 API/权限/流程。
- 打开版本结果不会执行用户 HTML；服务端不请求任何 HTML 资源。
- 旧格式、需求稳定指纹、人工保护、软删除和断点续跑行为不变；全量测试与前端构建通过。

### 阶段 B：原型包（待样本与评审决定）

支持 `.zip` 形式的 Axure/Mockplus/Webflow/代码原型包：只在内存中读取 ZIP；禁止路径穿越写盘；限制解压后字节总量、成员数、单文件大小和嵌套压缩比；只解析 HTML/本地相邻静态元数据，不执行 JS、不联网、不安装依赖；根据 `index.html` 与本地链接构建页面清单。需单独评估压缩炸弹、包内多入口、SPA 源码与 HTML 导出混装等边界，不能作为阶段 A 顺手加进来。

## 9. 测试矩阵建议（实施时，不在本轮执行）

| 范围 | 关键案例 | 预期 |
|---|---|---|
| 摄取 API | `.html/.htm`、不支持扩展名、超限、空文件、同内容重复 | 新格式走现有边界；哈希/去重/错误码符合既有语义 |
| 静态解析 | 多级标题、表格、多个表单、select/radio/checkbox、链接和 required/length/pattern | 有序结构与诊断数量一致，label/placeholder/约束保留 |
| 质量边界 | React 空壳、只有 canvas、乱码、格式破损、纯脚本生成内容 | 不伪成功；返回可读提示，非致命畸形按诊断降级 |
| 安全 | `<script>`、`onclick`、`javascript:`、远程 img/css/script、隐藏字段、恶意标签 | 不执行/不联网；不将代码或合成标签作为证据；前端仅转义展示 |
| 需求业务流 | 页面任务、表单约束、显式跳转与隐含成功结果 | 明确依据逐字引用；弱推断进入 needs_review；未知后端行为不生成显式规则 |
| 生命周期 | 重新解析成新版本、同项目去重、断点恢复、稳定指纹、已审核资产保护 | 沿用现有 DocumentVersion、检查点和资产保护语义 |
| 回归 | 现有 Markdown、DOCX、PDF、Excel/OpenAPI 摄取和需求分析 | 无行为退化；全量 pytest + frontend build |

建议准备 3 份脱敏真实原型样本：独立 HTML、Axure/Mockplus 导出包、AI 生成的 React/Vite 原型。阶段 A 先对独立 HTML 验收；样本覆盖率与不可抽取内容比例用于决定 ZIP 是否前移。

## 10. 风险与待评审决策

1. **MVP 是否纳入 ZIP？** 单文件最简单，但常见离线原型包依赖 CSS/图片/多页面；请以团队文件样本而不是行业印象决定。
2. **定义“可见文本”的边界**：静态 HTML 无法完整计算 CSS 隐藏、响应式布局、动态状态；MVP 应以 DOM 语义为准并显示限制。
3. **控件要求证据**：`required` 等属性值可作原文约束；推断标签和结构标记只能作上下文，证据验证要隔离。
4. **AI 原型空壳**：若页面只有 `root` 容器、内容在 bundle/runtime 中，应提示上传源包；不应尝试无沙箱执行。
5. **JSON 体量**：避免重复保存所有原文节点、DOM 树、解析文本和上下文文本；`raw` 保源码，`parsed` 存最小必要投影和诊断。
6. **用户如何评估收益**：首轮验收关注关键页面/字段/流程需求召回、错误推断数、证据可追溯和人工修订量，不以解析出的 DOM 元素数当质量指标。

## 11. 给 DeepSeek 的复评提示

```text
请对《HTML 原型需求分析方案（方案 28）》做独立技术与产品评审，不要直接重写代码。

背景：这是单用户本地运行的 FastAPI + Vue3/Vite + SQLite 测试平台。现有文档上传、版本、需求分块/异步分析、稳定指纹、原文证据逐字校验、软删除和人工资产保护均已实现。项目不希望新增依赖、数据库表或架构级复杂度。方案目标是读取 HTML 产品原型并走现有需求分析链路。

请重点回答：
1. 市场交付形态的判断是否准确？独立 HTML、Axure/Mockplus ZIP、Figma Make/v0 代码包各自适合怎样的 MVP 边界？请区分事实与推断。
2. 单 HTML 是否应作为阶段 A，还是 ZIP 必须进入首版？给出基于目标用户收益/实现成本/风险的明确建议。
3. 静态 DOM 抽取字段是否足够支持需求分析？哪些字段过度、缺少？如何处理页面分区、表单、校验、按钮、链接、隐藏元素和 SPA 空壳？
4. 对脚本不执行、不联网、HTML 不渲染的方案做安全审查，补充上传/解析/前端展示/LLM prompt-injection 风险。
5. 重点审查证据不变量：模型上下文中的合成结构标签不得通过现有 _quote_ok 冒充原文。是否建议给 Chunk 增加 evidence source，或有更小且可靠的实现？
6. 是否能在无迁移、无新增依赖的前提下复用现有 DocumentVersion、chunker、异步 job、审核与下游生成链路？请指出会破坏的现有语义。
7. 提出可验证的 P0/P1 分阶段实施清单、关键测试、验收指标和必须先做的样本调查。

输出格式：总体判断；必须修正的方案点（按 P0/P1/P2）；推荐 MVP 范围；架构与数据结构建议；证据/安全专项审查；测试与验收建议；仍需产品负责人决策的问题。不要把未执行的测试、市场份额或假设写成事实。
```

## 12. 参考资料（官方产品/安全文档）

- [Axure：Viewing and sharing prototypes](https://docs.axure.com/axure-rp/reference/viewing-sharing-prototypes/)：本地 HTML 输出与分享方式。
- [Mockplus DT：Export Files](https://help.mockplus.com/p/591) 与 [Mockplus RP：Download Offline Prototypes](https://help.mockplus.com/p/515)：离线 HTML 原型导出/解压后通过 `index.html` 预览。
- [Figma：Play your prototypes](https://help.figma.com/hc/en-us/articles/360040318013-Play-your-prototypes)、[Create a Figma Make file](https://help.figma.com/hc/en-us/articles/31304485164695-Create-a-Figma-Make-file) 与 [Get your code](https://help.figma.com/hc/en-us/articles/35710574222487-Beyond-the-basics-Using-Figma-Make)：设计原型交互预览、可运行原型、代码 ZIP/GitHub。
- [Vercel Academy：The v0 Way](https://changelog.vercel.com/academy/vercel-foundations/v0-way)：v0 生成可运行项目、代码结构和 GitHub 导入/协作。
- [OWASP Cross Site Scripting Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Cross_Site_Scripting_Prevention_Cheat_Sheet.html)、[OWASP Web Security Testing Guide: Stored XSS](https://owasp.org/www-project-web-security-testing-guide/stable/4-Web_Application_Security_Testing/07-Input_Validation_Testing/02-Testing_for_Stored_Cross_Site_Scripting/)：不可信 HTML 的处理与上传风险。
