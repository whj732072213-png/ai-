# 优先修复建议（按 P0 → P3）

> 本文是**修复建议**，不是已实施变更。按用户要求，先提交缺陷清单与修复方案，待审核后再讨论/实施。
> 修复原则：先修“数据正确性与可追溯性”，再修“生成数量与体验”；每一项都要有可自动化的验收标准。
> 代码位置基于当前 `78f3c29` 的代码地图，仅作定位参考。

---

## 0. 修复顺序总览

| 批次 | 目标 | 缺陷 | 建议周期 |
|---|---|---|---|
| 第 1 批（阻断） | 数据不被污染、接口流程可用 | DEF-001、DEF-002、DEF-003、DEF-008、DEF-009 | 1~2 周 |
| 第 2 批（核心质量） | 规则可追溯、推断可识别、领域不串 | DEF-004、DEF-005、DEF-006、DEF-007 | 1~2 周 |
| 第 3 批（体验/稳定性） | 刷新/深链/空文件/错误处理/质量提示 | DEF-010、DEF-014、DEF-015、DEF-016、DEF-017 | 1 周 |
| 第 4 批（规模/一致性） | 粒度/去重/编号/条件预期/批量/分类 | DEF-011、DEF-012、DEF-013、DEF-018、DEF-019 | 1~2 周 |

**放行门槛建议**：第 1、2 批全部关闭 + 回归通过，才考虑“内部试用”；第 3 批关闭后才考虑“个人稳定使用”；第 4 批关闭后才考虑对外演示。

---

## P0

### 1. DEF-001 同名文档跨项目劫持

| 项 | 内容 |
|---|---|
| 问题原因 | `ingest_document` 的 `logical` 查询只按 `name + doc_type`，未带 `project_id`；命中后执行 `logical.project_id = project_id`；版本号未取 `max(version)+1` |
| 影响范围 | 所有项目、所有同名同类型文档；需求/测试点/用例的 project_id 与文档不一致；版本历史重复 |
| 建议修改位置 | `backend/app/ingest/service.py`（`ingest_document`）；`backend/app/models/__init__.py` + 新迁移（`document_version` 唯一约束）；`backend/app/api/routes.py`（上传返回信息） |
| 预期修复效果 | 同名上传只在**当前项目**内复用/新建版本；绝不移动其他项目文档；版本号唯一递增；上传响应说明“新建/复用/新版本” |
| 验收标准 | 1) 项目 A 有同名文档，向项目 B 上传：B 新建文档，A 的 doc/需求/点/用例 project_id 不变；2) `(document_id, version)` 唯一；3) 连续上传 3 次版本为 1/2/3；4) 新增回归测试覆盖跨项目同名/同内容/同名不同内容 |
| 备注 | 需先备份真实库副本验证迁移；迁移必须可 downgrade |

---

## P1

### 2. DEF-002 Word 接口文档无解析入口

| 项 | 内容 |
|---|---|
| 问题原因 | `.docx` 固定识别为 `docx`；`doc_type_hint=api` 仅对 markdown/text 生效；无 docx 接口解析器；UI 仅对 openapi/api_markdown 显示接口按钮 |
| 影响范围 | 所有 Word 接口文档；当前两份接口文档完全无法走接口流程 |
| 建议修改位置 | `backend/app/ingest/detect.py`、`backend/app/ingest/service.py`、`backend/app/parsers/markdown_api.py`（或新增 `parsers/docx_api.py`）、`frontend/src/views/DocumentsView.vue` |
| 预期修复效果 | 上传 Word 接口文档可选择“按接口文档解析”，生成 **HR 31 / PAY 30** 个 ApiSpec（HR 含正文独有 8.1），含参数/必填/类型/响应/错误码；无法解析时给明确 400 提示，不再引导需求分析 |
| 验收标准 | 1) 两份原始 docx 直接上传：HR 解析 31 个（或解析 30 个 + 明确告警“正文另有 8.1 未入总览”），PAY 解析 30 个；2) 参数/响应/错误码字段数 >0；3) 页面出现“生成接口测试点/用例”；4) 不支持时 400 + 可读原因；5) 不修改原 docx；6) 数量差异有告警日志/UI 提示，不静默 |
| 备注 | 若短期不做 docx 解析，至少在 UI 明确“Word 接口文档暂不支持”，禁止走需求分析 |

### 3. DEF-003 分块表题/表格分离导致 20 条误报

| 项 | 内容 |
|---|---|
| 问题原因 | `TableCaption` 被当普通段落进入上一块；表格原子另起一块；`chunk.section` 只取块首；TOC 未过滤；标题不进入块文本 |
| 影响范围 | 所有含“表题+表格”的 docx；误报“内容缺失/范围待确认”，章节归属错误 |
| 建议修改位置 | `backend/app/requirement/chunker.py::_docx_ordered`、`_docx`；`backend/app/requirement/service.py`（chunk 元数据） |
| 预期修复效果 | 表题与表格同块；表格块携带表题/章节路径；TOC/封面不进入正文；章节归属正确；不再产生“表 X 缺失”误报 |
| 验收标准 | 1) HR 9 条、PAY 11 条误报全部消失；2) 每张表的内容与表题在同一 chunk；3) 2.3.2 本期不做 4 条不再被标范围待确认；4) 新增 fixture：表题+表格被 1200 字边界切开时仍同块；5) 26 条 R/24 个 E 的 section 正确 |
| 备注 | 同时修正 `document.raw` 不含表格的问题，或在 UI“原文”展示 `ordered_blocks` |

### 4. DEF-004 真实歧义识别 0/28

| 项 | 内容 |
|---|---|
| 问题原因 | 按块抽取，无跨块/跨表冲突检测；模型把修订记录/表题误当缺失；无规则冲突后处理 |
| 影响范围 | 所有需求分析结果；歧义被写成确定规则，误导测试设计 |
| 建议修改位置 | `backend/app/requirement/service.py`（分析后处理）、`backend/app/core/prompt.py`（澄清/冲突 Prompt）、`backend/app/quality/*`（冲突校验） |
| 预期修复效果 | 对 28 个基准歧义至少识别 70%；澄清含问题/原因/原文 quote；区分“分块上下文不足”与“文档真缺失”；冲突规则不写成确定规则；误报/漏报/重复提示分口径统计 |
| 验收标准 | 1) **漏报**：HR-A-01~14、PAY-A-01~14 命中 ≥20/28；2) **文档级误报**：假“表 X 缺失/范围待确认” ≤2 条；3) **元数据**：编写人/评审人待填不计入歧义；4) **重复提示**：单列统计，不混入误报；5) 0 条“5000 元确定不审核”这类未确认结论；6) 澄清问题可回答、不是“请补充” |
| 备注 | 可先做确定性检查（金额/日期/权限/状态关键词 + 同一字段多值），再叠加 LLM 评审 |

### 5. DEF-005 测试点 rule_refs 缺失

| 项 | 内容 |
|---|---|
| 问题原因 | 模板点写 rule_refs，LLM 点不写；覆盖统计在 candidate 阶段计算，未落库到每个点 |
| 影响范围 | 658/348 个测试点的规则追溯；覆盖率报表不可信 |
| 建议修改位置 | `backend/app/testpoint/requirement_rules.py`（`_llm_points`、`_build`、`regenerate_for_requirement`）、`backend/app/schemas.py`（点 schema）、`backend/app/testpoint/service.py`（统计） |
| 预期修复效果 | 每个测试点至少关联其来源需求的有效规则；无规则点明确标“无规则”；规则覆盖以落库 refs 计算 |
| 验收标准 | 1) 有规则需求的点 rule_refs 覆盖率 100%（或显式“无规则”）；2) 26/26 R 规则至少 1 个带引用点；3) `rules_covered` 与 DB refs 一致；4) 0 个“有规则但 0 引用”的 R 需求 |
| 备注 | LLM 输出增加 `covered_rules`，生成后按需求规则名匹配；匹配失败降级为模板 refs |

### 6. DEF-006 推断点未复核 + 无效场景

| 项 | 内容 |
|---|---|
| 问题原因 | review_status 由 rule.needs_confirmation 决定，未用点的 `reasoning_type`；无“操作是否存在/是否期望成功”的可行性校验；无冲突场景分级 |
| 影响范围 | 264/101 个 inferred 点；点 80 这类“禁止操作”的负向场景 |
| 建议修改位置 | `backend/app/testpoint/requirement_rules.py`（落库前设置 review_status）、`backend/app/quality/test_point_validator.py` |
| 预期修复效果 | 所有 inferred/unknown 点进入 needs_review；规则冲突按“复核/拒绝边界”处理：明确禁止+有错误码→可做负向；禁止但无入口→负向+needs_review；需不存在字段/期望成功→rejected；不搞“一刀切拒绝” |
| 验收标准 | 1) inferred 点 needs_review=100%；2) “在禁止操作上期望成功”的点=0；3) 每个负向点有“拒绝/无入口”的可验证预期；4) 点 80 改写为“尝试修改编码→无入口/被拒绝”+needs_review，或 rejected 且记录原因；5) rejected 点 100% 有原因 |
| 备注 | 可加“不可修改字段”规则白名单：组织编码/员工编号/证件号等 |

### 7. DEF-007 人资权限用例域污染

| 项 | 内容 |
|---|---|
| 问题原因 | 用例 Prompt 未注入项目/模块/领域实体；LLM 默认使用电商订单例子；无“实体-来源需求”绑定与语义校验；仅靠关键词黑名单无法覆盖未预置的越域实体 |
| 影响范围 | HR 所有通用规则用例；7 条已确认不可执行 |
| 建议修改位置 | `backend/app/core/prompt.py`（functional_case_prompt）、`backend/app/casegen/functional.py`（生成后校验）、`backend/app/quality/*`（实体 grounding 校验） |
| 预期修复效果 | 以“来源需求实体/字段白名单 + 语义 grounding”为主：HR 用例只用员工/组织/薪资/考勤/权限范围对象；未在来源需求出现的实体→needs_review/重生成；黑名单只作兜底，不是唯一手段 |
| 验收标准 | 1) HR 用例中订单/商品/商户/优惠券等越域实体=0（含训练时未见过的词）；2) 每条用例的实体能映射到来源需求/白名单，映射率 100%；3) 7 条权限用例改写为 HR 对象且可执行；4) 人工抽样 30 条领域一致率 ≥95%；5) PAY 订单域不受影响 |
| 备注 | 领域词表可配置（项目级），避免硬编码 |

### 8. DEF-008 接口测试点空模板

| 项 | 内容 |
|---|---|
| 问题原因 | 解析层无参数/响应/错误码；无 schema 时规则生成器固定产出 2 条/接口，expected 为空；auth_required 默认 true |
| 影响范围 | 138 个接口测试点（120 个空模板）；所有接口测试设计 |
| 建议修改位置 | `backend/app/parsers/markdown_api.py`、`backend/app/testpoint/service.py`、`backend/app/testpoint/rules.py`、`backend/app/api/routes.py` |
| 预期修复效果 | 每个接口按参数/必填/类型/枚举/边界/错误码生成可执行点；无 schema 时返回“信息不足”而不是空模板；鉴权用 `auth_mode` 区分用户令牌/应用签名/渠道签名/无鉴权，回调生成签名类点 |
| 验收标准 | 1) 空 expected 点=0；2) 每接口 ≥1 正常 + 1 必填缺失 + 1 类型/枚举 + 1 错误码（有文档时）；3) **HR 31（或 30+告警）/PAY 30** 全覆盖；4) **PAY 4 个回调接口 100% 为渠道签名**，0 条“缺 Authorization”点；5) 无 schema 时 0 点 + 明确原因 |
| 备注 | 参数点命名规范：`参数名 + 缺失/类型/边界/枚举`；错误码点必须带 code |

### 9. DEF-009 接口用例空壳/占位符/错误断言

| 项 | 内容 |
|---|---|
| 问题原因 | 无 schema 仍生成骨架；路径/query/body 未渲染；`${var}` 未解析；断言未校验 HTTP 200 契约与字段白名单；无业务码 |
| 影响范围 | 138 条接口用例（120 条空壳；18 条有内容但多数不可执行） |
| 建议修改位置 | `backend/app/casegen/service.py`、`backend/app/casegen/generator.py`、`backend/app/quality/test_case_validator.py`、`backend/app/parsers/markdown_api.py` |
| 预期修复效果 | 每条用例 request 完整（method/path/headers/params/body）、变量已解析、断言精确（HTTP/业务码/字段）；无 schema 不生成；可 dry-run 校验 |
| 验收标准 | 1) 空 request/assertions=0；2) `${}`/`{{}}`=0；3) 非 200 状态断言=0（文档规定 200）；4) 业务错误码断言覆盖 12/12；5) 宽泛状态码列表=0；6) 抽样 20 条可执行率 ≥80% |
| 备注 | 先生成“接口用例草稿 + 缺参清单”，不要生成空壳；宁缺毋滥 |

---

## P2

### 10. DEF-010 分析刷新/深链丢进度

| 项 | 内容 |
|---|---|
| 问题原因 | 路由 watch 在 loadDocuments 前用默认项目 replace query；`loadAnalyzeStatus` 只处理 `is_stalled`，不处理 running |
| 影响范围 | 所有运行中分析；刷新/重进/从上传跳转 |
| 建议修改位置 | `frontend/src/views/RequirementsView.vue`（loadProjects/loadDocuments/loadAnalyzeStatus）、`frontend/src/router/*` |
| 预期修复效果 | 刷新后保留 project_id/document_id；运行中 job 显示进度并轮询；失败/中断有明确入口 |
| 验收标准 | 1) 分析中刷新：URL 保留 document_id，页面显示 job 进度；2) 上传后“去分析”自动选中文档；3) 深链 `?project_id=3&document_id=9` 正常；4) 不重复启动 job |
| 备注 | 与 DEF-014 共用路由状态修复 |

### 11. DEF-011 需求过度拆分/重复/非需求内容

| 项 | 内容 |
|---|---|
| 问题原因 | Prompt“宁可拆细不可合并”；无去重合并；正文+第10章重复；TOC/封面/修订/上线检查未过滤 |
| 影响范围 | 644/562 条需求、94/103 模块、86/42 条重复澄清；复核成本 |
| 建议修改位置 | `backend/app/core/prompt.py`、`backend/app/requirement/service.py`（去重/合并）、`backend/app/requirement/chunker.py`（过滤 TOC/封面） |
| 预期修复效果 | 需求数显著下降且每条可独立测试；重复澄清 <5%；TOC/元数据/上线检查不进入需求；范围复述合并为一条 |
| 验收标准 | 1) HR/PAY 需求数 ≤ 基线上限（建议 HR≤250、PAY≤250，按模块核对）；2) 近似重复需求 <5%；3) 0 条密级/编写人/上线检查表条目；4) 每条需求含“对象+条件+预期” |
| 备注 | 先做保守过滤与合并，避免误删关键规则；用 R/E 覆盖率做回归 |

### 12. DEF-012 R/E 编号与章节追溯丢失

| 项 | 内容 |
|---|---|
| 问题原因 | 表格第一列/最后一列未稳定进入字段；HR/PAY 表现不一致 |
| 影响范围 | 26 条 R、24/22 个 E；测试点/用例无法回查 PRD |
| 建议修改位置 | `backend/app/requirement/extractor.py`、`backend/app/requirement/service.py`、`backend/app/models/__init__.py`（code/section 字段）、`backend/app/schemas.py` |
| 预期修复效果 | Requirement/BusinessRule 保存 R/E 编号与关联章节；测试点/用例继承 |
| 验收标准 | 1) R-01~R-26 编号 100% 出现；2) E-01~E-24/E-22 编号 100% 出现；3) 关联章节非空；4) 测试点/用例详情可看到编号 |
| 备注 | 需要迁移；旧数据可回填 | 

### 13. DEF-013 功能用例条件式预期/高待复核率

| 项 | 内容 |
|---|---|
| 问题原因 | 歧义未前置澄清；Prompt 允许 alternatives；无预期唯一性校验 |
| 影响范围 | 84/192、51/162 条件式预期；147/124 待复核 |
| 建议修改位置 | `backend/app/core/prompt.py`、`backend/app/casegen/functional.py`、`backend/app/quality/test_case_validator.py` |
| 预期修复效果 | draft 用例预期唯一、可观察；无法确定的内容进入澄清/待确认区，不生成“若A则X若B则Y”；质量用指标组评价，needs_review 率只作诊断 |
| 验收标准 | 1) draft 用例条件式预期=0；2) 预期不含“数据库…”作为唯一判据；3) 随机 30 条人工复核，可执行率 ≥80%；4) 追溯率（点/需求/规则）100%；5) 重复率 <5%；6) 领域一致率 ≥95%；7) needs_review 率仅报告，不单独设放行阈值 |
| 备注 | 对已存在用例可批量重跑/标记，不做破坏性覆盖 |

### 14. DEF-014 测试点页深链丢参

| 项 | 内容 |
|---|---|
| 问题原因 | 同 DEF-010：默认项目覆盖 query；requirement_ids 初始化晚 |
| 影响范围 | 需求→测试点跳转、分享链接、刷新 |
| 建议修改位置 | `frontend/src/views/TestpointsView.vue`（loadProjects/initRequirementIdsFromQuery/watch） |
| 预期修复效果 | `?project_id=3&requirement_ids=2842` 保留并显示对应点 |
| 验收标准 | 1) 深链不再落到项目 5；2) requirement_ids 过滤生效；3) 刷新后保持；4) 与 DEF-010 回归用例共用 |

### 15. DEF-015 空文件被接受

| 项 | 内容 |
|---|---|
| 问题原因 | 文本解析无空内容校验；分析允许 0 chunk |
| 影响范围 | 空/纯空白文档 |
| 建议修改位置 | `backend/app/ingest/service.py`、`backend/app/api/routes.py`、`backend/app/requirement/service.py` |
| 预期修复效果 | 上传 400“文件为空”；或分析 400“无有效内容” |
| 验收标准 | 0 字节/纯空白上传返回 400；不创建文档；分析 0 chunk 返回明确错误；回归测试 |

### 16. DEF-016 损坏 docx 500

| 项 | 内容 |
|---|---|
| 问题原因 | `extract_docx` 抛 BadZipFile 等，未捕获为 400 |
| 影响范围 | 损坏/改扩展名文件 |
| 建议修改位置 | `backend/app/api/routes.py`（upload 异常捕获）、`backend/app/ingest/extractors.py` |
| 预期修复效果 | 400 + “文件损坏或不是有效 docx” |
| 验收标准 | 伪造 docx 返回 400，无 traceback；日志记录原因；回归测试 |

### 17. DEF-017 质量检查误报/垃圾规则

| 项 | 内容 |
|---|---|
| 问题原因 | 覆盖检测用 LLM covered 名称，rule_refs 列全量规则；规则抽取把“责任人”列当规则 |
| 影响范围 | 35 条 HR 用例；3 条“责任人”规则；接口点 0 refs |
| 建议修改位置 | `backend/app/casegen/functional.py:421`、`backend/app/requirement/service.py`（规则过滤）、`backend/app/quality/*` |
| 预期修复效果 | 质量提示与 rule_refs 一致；过滤表头/责任人/完成标准；无规则时提示“未关联”而非“未覆盖” |
| 验收标准 | 1) “依据业务规则”与“规则未覆盖”互斥；2) 0 条“责任人”规则；3) 质量提示列出具体未覆盖规则；4) 回归用例 |

---

## P3

### 18. DEF-018 批量 5 个限制

| 项 | 内容 |
|---|---|
| 问题原因 | 前后端 `BULK_POINTS_LIMIT=5`，无自动分批 |
| 影响范围 | 644/562 需求的批量操作 |
| 建议修改位置 | `frontend/src/views/RequirementsView.vue`、`backend/app/api/routes.py` |
| 预期修复效果 | 支持按文档/项目全选自动分批；显示总进度/剩余批次 |
| 验收标准 | 一次选择 100 个需求可提交并显示 20 批进度；失败批次可重试；不重复生成 |

### 19. DEF-019 分类体系中英混用

| 项 | 内容 |
|---|---|
| 问题原因 | 模板与 LLM 各自定义 category |
| 影响范围 | 测试点/用例筛选、统计报表 |
| 建议修改位置 | `backend/app/schemas.py`、`backend/app/core/prompt.py`、前端 label 映射 |
| 预期修复效果 | 统一枚举 + 中文展示；筛选/统计口径一致 |
| 验收标准 | 1) category 仅出现枚举值；2) 前端筛选覆盖全部类型；3) 历史数据映射脚本可回填 |

---

## 回归与验收建议

### 必跑回归

1. `cd backend && ./.venv/bin/python -m pytest tests -q`（当前基线 400 passed，必须全绿）。
2. `cd frontend && npm run build`（必须无错误）。
3. 新增/补充：
   - 跨项目同名上传（DEF-001）；
   - docx 接口文档解析（DEF-002）；
   - 表题+表格跨块 fixture（DEF-003）；
   - 28 歧义基准（DEF-004）；
   - rule_refs 覆盖率（DEF-005/006）；
   - HR 实体 grounding/白名单 + 未见越域实体回归（DEF-007）；
   - 无 schema 接口点/用例拦截（DEF-008/009）；
   - 空/损坏文件（DEF-015/016）；
   - 路由深链/刷新（DEF-010/014）。

### 放行标准

- **内部试用**：P0=0、P1=0；接口流程可端到端；HR/PAY 真实歧义识别 ≥70%；接口参数覆盖率 ≥80%；用例 draft 可执行率 ≥60%；全量 pytest + build 通过。
- **个人稳定使用**：在内部试用基础上，P2 关闭 ≥80%；刷新/深链/空文件/损坏文件稳定；重复/并发无数据污染。
- **对外演示**：P0/P1=0；演示路径无阻断；明确标注“生成结果需人工复核”。

### 性能与执行摘要

详见 [performance-and-execution-summary.md](performance-and-execution-summary.md)。修复后回归时至少补齐：

- 同一文档的**完整重复基准**（当前只做了同内容重复上传缓存命中与中断续跑，未做完整二次生成）。
- 并发 2~3 个任务的阶段耗时、错误率、数据串扰检查。
- LLM 超时/坏模型/限流的受控注入（当前未测试）。
- 页面加载、API P95、DB 查询耗时与修复前对比（基线：页面 15~81ms、API 5~26ms、DB <1ms）。

### 不建议现在做的事

- 不要为了提高覆盖率批量生成更多测试点/用例——当前瓶颈是质量与追溯，不是数量。
- 不要先改 UI 文案掩盖问题——P0/P1 是数据与流程问题。
- 不要在未加回归测试前改分块器/上传逻辑——容易引入新的关联错误。
