下面给出 **v1.1** 完整文件。修订原则：只补“不做就无法通过 PRD 验收”的功能缺口，不做安全/性能的过度设计。所有修订点在文首「v1.1 修订摘要」中列出，并在正文用 `【v1.1】` 标注，便于你对照。

---

# Phase 1 需求中心实施计划（细化执行版 v1.1）

| 项       | 内容                                                         |
| -------- | ------------------------------------------------------------ |
| 文档名称 | Phase 1 需求中心实施计划（细化执行版）                       |
| 版本     | v1.1（待审查）                                               |
| 日期     | 2026-11-25                                                   |
| 工程根   | `/Users/wanghongjian/Documents/autotest-platform/backend`    |
| 依据     | `docs/plans/01-产品需求总框架.md`、`docs/plans/02-V1.0产品需求与范围说明书.md` |
| 状态     | 待审查修改；审查通过后方可实施                               |

> 本文是"执行蓝图"，不包含已生成代码。标注【新增】的文件当前不存在，标注【改造】的文件已存在。

---

## 0. v1.1 修订摘要（相对 v1）

只补充“不做就无法通过 PRD 验收”的功能项，未引入性能/安全/架构层面的额外设计。

| 编号 | 修订                                                         | 原因                                                         |
| ---- | ------------------------------------------------------------ | ------------------------------------------------------------ |
| R1   | 补测试点 PATCH / DELETE / bulk-review / regenerate API       | PRD 4.4 明确要求测试点编辑、删除、审核、部分重生成，v1 缺失  |
| R2   | 补需求 DELETE、用例 DELETE API                               | PRD 4.3/4.5 明确要求删除；v1 缺失                            |
| R3   | 功能用例生成补重复生成保护；TestCase 补 `manual_edited`（若盘点缺失） | PRD 验收九：已审核/人工修改资产不能被覆盖；v1 只写生成未写保护 |
| R4   | Document 补 `deleted_at` 软删除字段                          | D9 已定软删除，v1 无字段无法实现                             |
| R5   | 补 `GET /api/ai/call-logs`                                   | PRD 4.6 要求查看调用日志/失败原因；v1 仅写范围未给 API       |
| R6   | Evidence 入库前做 quote 校验（一句规则）                     | PRD 4.3“AI 不得把推测伪装成事实”的最低程序兜底               |
| R7   | 迁移 0006 补回填 `test_case.requirement_id/module_name`      | 保证旧接口用例可追溯                                         |
| R8   | P1A 增加“现状盘点”步骤                                       | 避免 TestPoint/TestCase/Document 已有字段被重复添加或误改    |
| R9   | 文档新版本分析不覆盖已审核需求（一句规则）                   | 防止新版本污染已审核资产                                     |
| R10  | Fernet key 从 `secret_key` 派生                              | 直接使用原字符串会导致 Fernet 初始化失败，属功能问题         |

未纳入（按你的要求，不过度设计）：meta schema 细化、clarifications 双写重构、LLM client 分层重构、前端契约先行大改、OpenAPI 门控大段说明、用例历史 API 扩展（复用现有 rollback）、密钥备份提示等。

---

## 1. 目标、范围、非目标

### 1.1 目标（对齐 PRD V1.0）
建立需求中心最小闭环：
`Project → Document → Requirement/BusinessRule/Evidence → TestPoint → FunctionalCase → 人工审核 → Excel 导出`，并提供本地前端工作台。

### 1.2 范围
- 项目 CRUD 与资产归属
- 文档中心（上传/预览/解析状态/版本/删除/重新解析/关联项目）
- AI 需求分析（分块抽取、三态、证据、待澄清、人工审核）
- 需求驱动测试点（多对多关联、去重、审核、删除、部分重生成）
- 功能测试用例（前置/步骤/数据/预期、版本、审核、删除、Excel 导出）
- AI 配置中心（模型/Key 加密/连接测试/Prompt/调用日志）
- 前端工作台（Vue3 + TS + Vite + Element Plus）

### 1.3 非目标（本阶段不做）
Redis/消息队列、多用户/权限、RAG 知识库、UI 自动化、远程执行、多 Agent、微服务。

### 1.4 现有能力处置
OpenAPI 解析、契约断言、执行、执行安全保留为 V1.1+，**不删除、不阻塞**；需求中心与接口中心通过 `source/kind` 区分。OpenAPI 文档不进入需求分析。

---

## 2. 决策冻结表（请审查）

| 编号        | 决策                      | 推荐值                                           | 影响           | 状态   |
| ----------- | ------------------------- | ------------------------------------------------ | -------------- | ------ |
| D1          | 主线                      | PRD V1.0 需求中心优先，接口/执行降级 V1.1+       | 迭代顺序       | 待审查 |
| D2          | 功能用例建模              | 扩展 `TestCase`（case_type=functional/api）      | 复用审核/版本  | 待审查 |
| D3          | 需求测试点建模            | `TestPoint` 扩展 + `RequirementTestPoint` 多对多 | 追溯关系       | 待审查 |
| D4          | `test_point.api_spec_id`  | 改为 nullable                                    | 支持需求点     | 待审查 |
| D5          | 项目回填                  | 现有数据挂「默认项目」                           | 迁移           | 待审查 |
| D6          | AI Key                    | 平台内配置 + Fernet 加密、不回传                 | 安全           | 待审查 |
| D7          | 前端                      | 现在启动，F1–F5 分批                             | 交付形态       | 待审查 |
| D8          | 长任务                    | 同步 + 轮询，不做队列                            | 符合 PRD       | 待审查 |
| D9          | 文档删除                  | 软删除 + 影响确认，不物理删资产                  | 数据安全       | 待审查 |
| D10         | 需求抽取                  | 分块 + LLM 结构化，不做 RAG                      | 质量/成本      | 待审查 |
| D11【v1.1】 | 项目/需求/测试点/用例删除 | 统一默认软删除/归档，`confirm=true` 返回影响统计 | 数据安全       | 待审查 |
| D12【v1.1】 | 文档新版本分析            | 已审核/锁定需求不覆盖、不合并证据，仅提示待确认  | 保护已审核资产 | 待审查 |

---

## 3. 现状基线（已存在，不改语义）

- 数据表：Document, DocumentVersion, ApiSpec, TestPoint, TestCase, TestCaseVersion, Environment, Execution, ExecutionResult, LlmCallLog, LlmCache, PromptTemplate, PlatformSetting, ReviewRecord, GenerationBatch, AiJob。
- 迁移：0001–0004（Alembic）。
- 可复用底座：文档摄取/版本/诊断、指纹/去重/软归档/人工保护、审核/审计、用例版本/diff/rollback、LLM 封装/缓存/日志/结构化校验/needs_review、url_guard、openpyxl。
- 关键代码位置：
  - `app/ingest/service.py`：`ingest_document`
  - `app/core/fingerprint.py`：`build/rule_key/llm_key/fuzz_key`
  - `app/core/llm_client.py`：`call_structured`
  - `app/testpoint/service.py`：`generate_and_store`
  - `app/casegen/service.py`：`generate_cases_and_store`
  - `app/api/routes.py`：现有端点

### 3.1【v1.1】P1A 现状盘点（执行前置，不写业务代码）

在动迁移前，先输出现状清单并确认，避免重复加列或破坏现有语义：

1. `Document/TestPoint/TestCase/PromptTemplate/LlmCallLog` 现有字段清单，重点确认是否已有：`deleted_at/status`、`preconditions/evidence/source`、`manual_edited/locked`、`task_type`。
2. 现有路由前缀清单（确认 `/api` 与旧前缀兼容方式）。
3. 现有 TestCase 版本/diff/rollback 端点是否可直接复用。
4. `llm_client._client()` 当前读取配置的方式。
5. OpenAPI 文档类型在现有 TestPoint 生成链路中的处理方式。

盘点结论经确认后，才进入 P1A 实施。

---

## 4. 数据模型详细设计

### 4.1 新增表

#### Project
| 字段        | 类型        | 约束/默认                 | 说明            |
| ----------- | ----------- | ------------------------- | --------------- |
| id          | Integer     | PK                        |                 |
| name        | String(255) | unique, not null          | 项目名          |
| description | Text        | default ""                |                 |
| system_url  | String(512) | default ""                | 被测系统地址    |
| status      | String(32)  | default "active"          | active/archived |
| created_at  | DateTime    | default now               |                 |
| updated_at  | DateTime    | default now, onupdate now |                 |

#### Requirement
| 字段                | 类型        | 约束/默认                        | 说明                                 |
| ------------------- | ----------- | -------------------------------- | ------------------------------------ |
| id                  | Integer     | PK                               |                                      |
| project_id          | Integer     | FK project.id, nullable, index   | 迁移后回填                           |
| document_id         | Integer     | FK document.id, index            | 来源文档                             |
| document_version_id | Integer     | FK document_version.id, nullable | 来源版本                             |
| module_name         | String(128) | default "", index                | 业务模块                             |
| title               | String(512) | not null                         | 需求标题                             |
| description         | Text        | default ""                       |                                      |
| preconditions       | JSON        | default list                     | 前置条件                             |
| postconditions      | JSON        | default list                     | 后置条件                             |
| priority            | String(8)   | default "P2"                     | P0–P3                                |
| confidence          | Float       | default 0.0                      | 分析置信度                           |
| reasoning_type      | String(16)  | default "unknown"                | explicit/inferred/unknown            |
| review_status       | String(32)  | default "draft"                  | draft/needs_review/approved/rejected |
| clarifications      | JSON        | default list                     | 待澄清摘要                           |
| meta                | JSON        | default dict                     | 角色/状态/异常等扩展                 |
| fingerprint         | String(64)  | index, default ""                | 去重                                 |
| locked              | Boolean     | default False                    | 人工保护                             |
| manual_edited       | Boolean     | default False                    |                                      |
| stale               | Boolean     | default False                    | 软归档                               |
| deleted_at【v1.1】  | DateTime    | nullable, index                  | 软删除                               |
| created_at          | DateTime    | default now                      |                                      |
| updated_at          | DateTime    | default now, onupdate now        |                                      |

#### BusinessRule
| 字段               | 类型        | 约束/默认                      | 说明                           |
| ------------------ | ----------- | ------------------------------ | ------------------------------ |
| id                 | Integer     | PK                             |                                |
| project_id         | Integer     | FK project.id, nullable, index |                                |
| requirement_id     | Integer     | FK requirement.id, index       |                                |
| name               | String(255) | not null                       | 规则名                         |
| description        | Text        | default ""                     |                                |
| rule_type          | String(32)  | default "business"             | business/permission/state/data |
| is_explicit        | Boolean     | default True                   | 是否文档明确                   |
| needs_confirmation | Boolean     | default False                  |                                |
| reasoning_type     | String(16)  | default "unknown"              |                                |
| review_status      | String(32)  | default "draft"                |                                |
| fingerprint        | String(64)  | index, default ""              |                                |
| created_at         | DateTime    | default now                    |                                |

#### Evidence
| 字段                | 类型        | 约束/默认                        | 说明                      |
| ------------------- | ----------- | -------------------------------- | ------------------------- |
| id                  | Integer     | PK                               |                           |
| project_id          | Integer     | FK project.id, nullable          |                           |
| document_id         | Integer     | FK document.id                   |                           |
| document_version_id | Integer     | FK document_version.id, nullable |                           |
| target_type         | String(32)  | index                            | requirement/business_rule |
| target_id           | Integer     | index                            |                           |
| section             | String(255) | default ""                       | 章节                      |
| page                | Integer     | nullable                         | 页码                      |
| paragraph           | Integer     | nullable                         | 段落序号                  |
| quote               | Text        | default ""                       | 原文片段                  |
| created_at          | DateTime    | default now                      |                           |

索引：`(target_type, target_id)`。

#### Clarification
| 字段           | 类型       | 约束/默认                | 说明                  |
| -------------- | ---------- | ------------------------ | --------------------- |
| id             | Integer    | PK                       |                       |
| requirement_id | Integer    | FK requirement.id, index |                       |
| question       | Text       | not null                 | 待澄清问题            |
| reason         | Text       | default ""               | 歧义原因              |
| status         | String(32) | default "open"           | open/resolved/ignored |
| created_at     | DateTime   | default now              |                       |

#### RequirementTestPoint（多对多）
| 字段           | 类型     | 约束/默认                |
| -------------- | -------- | ------------------------ |
| id             | Integer  | PK                       |
| requirement_id | Integer  | FK requirement.id, index |
| test_point_id  | Integer  | FK test_point.id, index  |
| created_at     | DateTime | default now              |

唯一约束：`(requirement_id, test_point_id)`。

#### AIModelConfig
| 字段               | 类型        | 约束/默认                 | 说明            |
| ------------------ | ----------- | ------------------------- | --------------- |
| id                 | Integer     | PK                        |                 |
| provider           | String(32)  | default "deepseek"        | deepseek/openai |
| base_url           | String(512) | not null                  |                 |
| model              | String(128) | not null                  |                 |
| api_key_ciphertext | Text        | default ""                | Fernet 密文     |
| temperature        | Float       | default 0.0               |                 |
| params             | JSON        | default dict              |                 |
| is_active          | Boolean     | default True              |                 |
| created_at         | DateTime    | default now               |                 |
| updated_at         | DateTime    | default now, onupdate now |                 |

### 4.2 改造表

#### Document
| 变更                 | 类型                                   | 说明                                |
| -------------------- | -------------------------------------- | ----------------------------------- |
| + project_id         | Integer FK project.id, nullable, index | 回填默认项目                        |
| + deleted_at【v1.1】 | DateTime nullable, index               | 软删除；列表/统计/分析/导出默认过滤 |

#### TestPoint
| 变更                    | 类型                     | 说明                                      |
| ----------------------- | ------------------------ | ----------------------------------------- |
| + project_id            | Integer, nullable, index |                                           |
| + requirement_id        | Integer, nullable, index | 主需求/生成来源                           |
| + module_name           | String(128), default ""  |                                           |
| + expected_behavior     | Text, default ""         | 预期行为                                  |
| + preconditions【v1.1】 | JSON, default list       | PRD 4.4 字段；P1A 盘点已有则跳过          |
| + evidence【v1.1】      | JSON, default list       | PRD 4.4 字段；P1A 盘点已有则跳过          |
| + source【v1.1】        | String(32), default ""   | PRD generation_source；P1A 盘点已有则跳过 |
| + manual_edited【v1.1】 | Boolean, default False   | 保护判定；P1A 盘点已有则跳过              |
| + deleted_at【v1.1】    | DateTime nullable, index | 软删除                                    |
| ~ api_spec_id           | 改为 nullable            | 需求点无接口                              |

#### TestCase
| 变更                    | 类型                             | 说明                             |
| ----------------------- | -------------------------------- | -------------------------------- |
| + case_type             | String(16), default "api", index | api/functional                   |
| + project_id            | Integer, nullable, index         |                                  |
| + requirement_id        | Integer, nullable, index         |                                  |
| + module_name           | String(128), default ""          |                                  |
| + preconditions         | JSON, default list               |                                  |
| + steps                 | JSON, default list               |                                  |
| + test_data             | JSON, default dict               |                                  |
| + expected_result       | Text, default ""                 |                                  |
| + manual_edited【v1.1】 | Boolean, default False           | 重复生成保护；P1A 盘点已有则跳过 |
| + deleted_at【v1.1】    | DateTime nullable, index         | 软删除                           |

旧数据回填：`case_type='api'`。

#### PromptTemplate
| 变更        | 类型                          | 说明                                                         |
| ----------- | ----------------------------- | ------------------------------------------------------------ |
| + task_type | String(32), default "", index | requirement_extraction/requirement_testpoint/functional_case 等 |

### 4.3 关系
- Project 1–N Document/Requirement
- Document 1–N Requirement、1–N DocumentVersion
- Requirement 1–N BusinessRule、1–N Clarification、N–N TestPoint（RequirementTestPoint）
- TestPoint 1–N TestCase
- Evidence 多态关联 Requirement / BusinessRule

说明：`TestPoint.requirement_id` 表示“主需求/生成来源”，`RequirementTestPoint` 表示完整多对多。写入时保证主需求同步存在于多对多表中。

---

## 5. 迁移详细方案

### 5.1 `0005_requirement_center`
upgrade：
1. create_table: project, requirement, business_rule, evidence, clarification, requirement_test_point, ai_model_config
2. batch_alter document: add project_id, deleted_at
3. batch_alter prompt_template: add task_type
4. 数据回填：
   - insert 默认项目（name=`默认项目`）若不存在
   - `UPDATE document SET project_id = <default_id> WHERE project_id IS NULL`
   downgrade：drop 新增列/表（仅迁移回滚，不用于生产回退资产）。

### 5.2 `0006_test_asset_extend`
upgrade：
1. batch_alter test_point: add project_id/requirement_id/module_name/expected_behavior/preconditions/evidence/source/manual_edited/deleted_at；alter api_spec_id nullable（P1A 盘点已有的列跳过）
2. batch_alter test_case: add case_type/project_id/requirement_id/module_name/preconditions/steps/test_data/expected_result/manual_edited/deleted_at
3. 回填：
   - `UPDATE test_case SET case_type='api' WHERE case_type IS NULL OR case_type=''`
   - test_point.project_id = api_spec.document.project_id（关联存在的）
   - test_case.project_id = test_point.project_id（关联存在的）
   - 【v1.1】test_case.requirement_id = test_point.requirement_id（关联存在的）
   - 【v1.1】test_case.module_name = test_point.module_name（关联存在的且 test_case 为空）
   downgrade：drop 新增列，恢复 api_spec_id 非空需先校验无 NULL（否则拒绝 downgrade 并提示）。

### 5.3 迁移原则
- 全部 Alembic，增量，不删表、不清数据。
- SQLite 使用 `batch_alter_table`。
- 迁移脚本内回填使用 `op.get_bind()` 执行，幂等。
- 每个迁移提供测试：空库 upgrade、旧库带数据 upgrade、downgrade（0006 需空需求点）。

---

## 6. 后端文件细化

### 6.1【新增】`app/requirement/__init__.py`

### 6.2【新增】`app/requirement/chunker.py`
职责：把文档解析结果切分为带位置的块。
```python
@dataclass
class Chunk:
    index: int
    section: str
    page: int | None
    paragraph_start: int | None
    paragraph_end: int | None
    text: str

def chunk_document(parsed: dict, doc_type: str, *, max_chars: int = 1200, min_chars: int = 200) -> list[Chunk]
```
算法：
- markdown：按标题分段，超长按段落二次切分。
- pdf：按页，超长按段落切分（记录 page）。
- docx：按标题 section + 段落累积（记录 paragraph 序号）。
- xlsx：按 sheet 行聚合为文本块（section=sheet 名）。
- text：按空行/长度切分。
- 保证：每块保留 section/page/paragraph，供 Evidence 使用；空块丢弃。

### 6.3【新增】`app/requirement/extractor.py`
Pydantic 结构：
```python
class ExtractedEvidence(BaseModel):
    quote: str
    section: str = ""
    page: int | None = None
    paragraph: int | None = None

class ExtractedRule(BaseModel):
    name: str
    description: str = ""
    rule_type: str = "business"
    is_explicit: bool = True
    needs_confirmation: bool = False
    reasoning_type: Literal["explicit","inferred","unknown"] = "explicit"

class ExtractedRequirement(BaseModel):
    module_name: str = ""
    title: str
    description: str = ""
    preconditions: list[str] = []
    postconditions: list[str] = []
    priority: str = "P2"
    confidence: float = 0.0
    reasoning_type: Literal["explicit","inferred","unknown"] = "inferred"
    rules: list[ExtractedRule] = []
    evidence: list[ExtractedEvidence] = []
    clarifications: list[str] = []

class RequirementExtractionResult(BaseModel):
    requirements: list[ExtractedRequirement] = []
```
函数：
```python
def extract_from_chunk(chunk: Chunk, *, spec_hash: str = "", operation_id: str = "") -> RequirementExtractionResult
```
- 调用 `llm_client.call_structured(system, user, RequirementExtractionResult, ...)`。
- 失败（重试后）返回空结果并抛出内部错误由 service 标记。
三态强制规则（在 service 中）：
- evidence 为空 且 reasoning_type=explicit -> 降级为 inferred，confidence 降低。
- reasoning_type=unknown -> 生成 Clarification，review_status=needs_review。
- 禁止把 inferred/unknown 写入 `is_explicit=True`。
- 【v1.1】evidence.quote 规范化空白后需能在当前 `chunk.text` 中找到；找不到则丢弃该条 evidence，并按上一条规则降级/标记 needs_review。

### 6.4【新增】`app/requirement/service.py`
```python
def analyze_document(db, document, *, dry_run=False, job_id=None) -> dict
def list_requirements(db, *, project_id=None, document_id=None, status=None, page=1, size=20) -> tuple[list[Requirement], int]
def get_requirement(db, requirement_id) -> dict   # 含 rules/evidence/clarifications
def update_requirement(db, requirement_id, payload, reviewer="system") -> Requirement
def delete_requirement(db, requirement_id, *, confirm=False) -> dict  # 【v1.1】软删除+影响统计
def bulk_review(db, ids, action, reason="", dry_run=False) -> dict
```
`analyze_document` 流程：
1. 取 `document.versions` 最新版 parsed（无则报错）。
2. `chunk_document`。
3. 逐块 `extract_from_chunk`（失败计入 errors）。
4. 合并去重：fingerprint=`build({kind:"requirement", document_id, module, normalize_title(title)})`。
5. upsert：已存在且 locked/approved/manual → 跳过并合并 evidence；否则更新。规则按 `build({kind:"rule", requirement_fp, normalize(name)})`。
   【v1.1】若分析来源为“同一文档的新版本”：已审核/锁定需求跳过且**不合并证据**，仅标记“有新版本待确认”。
6. 写 Evidence（target_type/target_id）。
7. unknown/无证据 → needs_review + Clarification。
8. AiJob 记录类型 `requirement_analysis`、prompt_version、统计。
9. dry_run 只统计不写。
返回统计：`{chunks, requirements_inserted, updated, skipped_protected, needs_review, clarifications, errors}`。

### 6.5【新增】`app/testpoint/requirement_rules.py`
```python
def generate_for_requirement(requirement, rules) -> list[dict]
def regenerate_for_requirement(db, requirement_id, *, use_llm=True, dry_run=False) -> dict  # 【v1.1】
```
- 确定性策略优先：正常流程、异常（缺参/非法）、边界、权限、状态流转、重复提交/幂等；仅在适用时生成。
- 可选 LLM 补充业务场景（复用 call_structured，输出 `LLMPointList`）。
- 产出 TestPoint 字段：`requirement_id`、`project_id`、`module_name`、`category`、`priority`、`expected_behavior`、`evidence`、`source="requirement"`、`sources=["requirement"]`、`review_status`、`fingerprint`。
- 指纹：`rule_key(owner=f"requirement:{id}", category, "", "", normalized(title))` 或 `llm_key`。
- 写入关联 `RequirementTestPoint`（主需求同步写入）。
- 复用增量 upsert/保护：已存在且 locked/approved/manual_edited → 跳过，不覆盖。
- 【v1.1】`regenerate_for_requirement` 语义：对指定需求重跑生成，新增缺失测试点、跳过受保护测试点，返回 `{inserted, skipped_protected, updated}`。

### 6.6【新增】`app/casegen/functional.py`
Pydantic：
```python
class FunctionalCase(BaseModel):
    title: str
    preconditions: list[str] = []
    steps: list[str] = []
    test_data: dict = {}
    expected_result: str
    case_type: str = "functional"
    priority: str = "P1"
```
```python
def generate_for_point(point, *, use_llm=True) -> list[dict]
```
- 结构化点（无 request）：调 LLM 生成功能用例。
- 【v1.1】失败或字段不完整（缺 title/steps/expected_result）→ 不落正式用例，仅记录 AiJob/LlmCallLog 错误并计入 needs_review 统计。
- 产出 TestCase 行：`case_type="functional"`、`test_point_id`、`requirement_id`、`project_id`、`module_name`、`steps/test_data/expected_result/preconditions`、`status="draft"`、`fingerprint=build({kind:"case_functional", point:point.id, title:norm})`。
- 【v1.1】upsert 保护：fingerprint 已存在且 `status=approved` 或 `locked` 或 `manual_edited` → 跳过不覆盖；否则更新草稿。
- 写入 TestCaseVersion(v1)（新插入时）。

### 6.7【新增】`app/casegen/excel_export.py`
```python
def export_cases_excel(db, *, project_id: int | None, output: str, statuses=("approved",), case_type="functional") -> dict
```
- 列：用例编号、标题、项目、模块、关联需求、关联测试点、用例类型、优先级、前置条件、测试步骤、测试数据、预期结果、审核状态、创建时间、更新时间。
- 默认排除 `deleted_at` 非空记录。
- openpyxl 写入；表头加粗、列宽、自动换行。
- 输出限制 `storage/exports`（复用 `_safe_output` 思路）。

### 6.8【新增】`app/core/crypto.py`
```python
def encrypt(plaintext: str) -> str
def decrypt(token: str) -> str
```
- 基于 `cryptography.fernet.Fernet`。
- 【v1.1】密钥派生：`Fernet(base64.urlsafe_b64encode(hashlib.sha256(settings.secret_key.encode()).digest()))`；`settings.secret_key` 为空时 encrypt/decrypt 抛明确异常，AI 配置保存前校验。

### 6.9【新增】`app/ai/__init__.py`、`app/ai/config_service.py`
```python
def save_model_config(db, payload) -> AIModelConfig   # 加密 key
def get_model_config(db) -> AIModelConfig | None
def test_connection(db) -> dict   # 调一次极小 prompt，返回 ok/error
def list_prompts(db, task_type=None)
def save_prompt(db, payload)
def list_call_logs(db, *, task_type=None, status=None, page=1, size=20)  # 【v1.1】
```
- API 返回配置时**不含明文 Key**（返回 `has_key: bool`）。
- 【v1.1】`list_call_logs` 复用 LlmCallLog，返回时间、任务类型、模型、prompt_version、耗时、token、成功/失败原因；不返回 API Key。

### 6.10【改造】现有文件
| 文件                       | 改动                                                         |
| -------------------------- | ------------------------------------------------------------ |
| `app/models/__init__.py`   | 新增 7 表；TestPoint/TestCase/Document/PromptTemplate 加列（含 v1.1 补列） |
| `app/api/routes.py`        | 新增项目/需求/需求测试点/功能用例/导出/AI 配置/调用日志端点；文档上传带 project_id |
| `app/ingest/service.py`    | `ingest_document(..., project_id=None)`，写 Document.project_id |
| `app/core/prompt.py`       | 新增 3 个任务 prompt + 版本常量                              |
| `app/core/llm_client.py`   | `_client()` 优先读 AIModelConfig（解密），否则用环境配置     |
| `app/core/config.py`       | 新增 `secret_key: str = ""`                                  |
| `app/testpoint/service.py` | 查询按 `api_spec_id` 过滤保持不变（需求点 api_spec_id 为 NULL 自动排除）；新增需求点写入复用保护逻辑 |
| `app/casegen/service.py`   | 区分 case_type；接口用例逻辑不变                             |
| `requirements.txt`         | 显式加入 `cryptography`                                      |

---

## 7. Prompt 设计

### 7.1 `requirement_extraction`（system）
- 角色：资深需求分析师。
- 约束：
  - 只依据给定文本，不得编造；无依据→reasoning_type=unknown。
  - 区分 explicit / inferred / unknown。
  - 每条规则尽量给 evidence（quote+section/page/paragraph）。
  - 输出严格 JSON（RequirementExtractionResult schema）。
- user：`chunk.text` + 文档标题 + 位置信息 + "只输出 JSON"。

### 7.2 `requirement_testpoint`
- 输入：需求 + 规则 + 测试设计方法。
- 输出：`LLMPointList`（title/description/priority/category），禁止覆盖基础字段校验类。

### 7.3 `functional_case`
- 输入：测试点 + 需求 + 规则。
- 输出：`FunctionalCase`（前置/步骤/数据/预期），预期必须可验证；无依据不编造。

### 7.4 版本管理
- 每个 prompt 有 `task_type` + `version`；`call_structured` 记录 `prompt_version` 到 `llm_call_log` 与 `ai_job`。

---

## 8. API 规格（Phase 1 增量）

> 统一：`Page<T> = {items,total,page,size}`；错误用 HTTPException(detail)；不破坏现有端点。新增端点统一 `/api` 前缀，旧端点保留兼容。

### 项目
| 方法   | 路径                       | 请求                            | 响应                                                         |
| ------ | -------------------------- | ------------------------------- | ------------------------------------------------------------ |
| GET    | `/api/projects`            | `?keyword&page&size`            | Page<Project>                                                |
| POST   | `/api/projects`            | `{name,description,system_url}` | Project                                                      |
| GET    | `/api/projects/{id}`       |                                 | Project + 资产统计                                           |
| PATCH  | `/api/projects/{id}`       | 同上可选                        | Project                                                      |
| DELETE | `/api/projects/{id}`       | `?confirm=true`                 | `{deleted, affected:{documents,requirements,testpoints,testcases}}`（归档软删） |
| GET    | `/api/projects/{id}/stats` |                                 | 数量统计                                                     |

### 文档
| 方法   | 路径                           | 说明                            |
| ------ | ------------------------------ | ------------------------------- |
| POST   | `/api/documents/upload`        | 增加 `project_id`（Form）       |
| GET    | `/api/projects/{id}/documents` | 项目文档列表（排除 deleted_at） |
| POST   | `/api/documents/{id}/reparse`  | 重新解析（新版本）              |
| DELETE | `/api/documents/{id}`          | 软删除，返回影响统计            |

### 需求分析
| 方法           | 路径                                    | 请求                                              | 响应                                               |
| -------------- | --------------------------------------- | ------------------------------------------------- | -------------------------------------------------- |
| POST           | `/api/documents/{id}/analyze`           | `{dry_run}`                                       | `{job_id, stats}`                                  |
| GET            | `/api/requirements`                     | `?project_id&document_id&review_status&page&size` | Page<Requirement>（排除 deleted_at）               |
| GET            | `/api/requirements/{id}`                |                                                   | Requirement + rules + evidence + clarifications    |
| PATCH          | `/api/requirements/{id}`                | 可编辑字段 + reviewer/reason                      | Requirement（写 ReviewRecord）                     |
| DELETE【v1.1】 | `/api/requirements/{id}`                | `?confirm=true`                                   | `{deleted, affected:{testpoints,cases}}`（软删除） |
| POST           | `/api/requirements/bulk-review`         | `{ids,action,reason,dry_run}`                     | 统计                                               |
| GET            | `/api/requirements/{id}/evidence`       |                                                   | Evidence 列表                                      |
| GET            | `/api/requirements/{id}/clarifications` |                                                   | Clarification 列表                                 |
| PATCH          | `/api/clarifications/{id}`              | `{status}`                                        | Clarification                                      |

### 需求驱动测试点
| 方法           | 路径                                           | 请求                                                       | 响应                                    |
| -------------- | ---------------------------------------------- | ---------------------------------------------------------- | --------------------------------------- |
| POST           | `/api/requirements/{id}/testpoints/generate`   | `{use_llm,dry_run}`                                        | `{job_id, stats}`                       |
| POST【v1.1】   | `/api/requirements/{id}/testpoints/regenerate` | `{use_llm,dry_run}`                                        | `{job_id, stats}`                       |
| GET            | `/api/testpoints`                              | `?project_id&requirement_id&review_status&stale&page&size` | Page<TestPoint>（排除 deleted_at）      |
| GET            | `/api/testpoints/{id}`                         |                                                            | TestPoint                               |
| PATCH【v1.1】  | `/api/testpoints/{id}`                         | 可编辑字段 + reviewer/reason                               | TestPoint（写 ReviewRecord）            |
| DELETE【v1.1】 | `/api/testpoints/{id}`                         | `?confirm=true`                                            | `{deleted, affected:{cases}}`（软删除） |
| POST【v1.1】   | `/api/testpoints/bulk-review`                  | `{ids,action,reason,dry_run}`                              | 统计                                    |

### 功能用例
| 方法           | 路径                             | 请求                                                   | 响应                              |
| -------------- | -------------------------------- | ------------------------------------------------------ | --------------------------------- |
| POST           | `/api/testpoints/generate-cases` | `{test_point_ids,use_llm,dry_run}`                     | `{job_id, stats}`                 |
| GET            | `/api/testcases`                 | `?project_id&test_point_id&case_type&status&page&size` | Page<TestCase>（排除 deleted_at） |
| GET            | `/api/testcases/{id}`            |                                                        | TestCase                          |
| PATCH          | `/api/testcases/{id}`            | 编辑字段 + reviewer/reason                             | TestCase（写版本）                |
| DELETE【v1.1】 | `/api/testcases/{id}`            | `?confirm=true`                                        | `{deleted}`（软删除）             |
| POST           | `/api/testcases/export-excel`    | `{project_id,output,statuses}`                         | `{output,count}`                  |

### AI 配置
| 方法        | 路径                      | 请求                                             | 响应                                                         |
| ----------- | ------------------------- | ------------------------------------------------ | ------------------------------------------------------------ |
| GET         | `/api/ai/config`          |                                                  | `{provider,base_url,model,temperature,has_key,is_active}`（无明文 Key） |
| PUT         | `/api/ai/config`          | `{provider,base_url,model,api_key?,temperature}` | 同上（保存后不回传 Key）                                     |
| POST        | `/api/ai/test-connection` | `{}`                                             | `{ok,latency_ms,error?}`                                     |
| GET         | `/api/ai/prompts`         | `?task_type`                                     | Prompt[]                                                     |
| POST        | `/api/ai/prompts`         | `{name,task_type,version,content,is_active}`     | Prompt                                                       |
| PATCH       | `/api/ai/prompts/{id}`    | 同上                                             | Prompt                                                       |
| GET【v1.1】 | `/api/ai/call-logs`       | `?task_type&status&page&size`                    | Page<LlmCallLog>（不含 Key）                                 |

兼容：现有 `/documents`、`/testpoints/{id}`、`/testcases/{id}`、`/review-records`、`/jobs`、`/executions`、`/environments`、`/settings` 保留。

---

## 9. 前端工作台细化

### 9.1 技术栈
Vue3 + TypeScript + Vite + Element Plus + Pinia + Vue Router + Axios；契约驱动 `openapi-typescript`；feature-based 目录。

### 9.2 目录
```
frontend/
├── vite.config.ts  tsconfig.json  package.json  .env.development
├── scripts/gen-api.mjs
└── src/
    ├── main.ts  App.vue
    ├── router/{index.ts,routes.ts}
    ├── api/{http.ts,generated/schema.d.ts}
    ├── layouts/MainLayout.vue
    ├── components/{DataTable,PriorityTag,StatusTag,SourceTag,JsonEditor}.vue
    ├── composables/{usePagination,usePolling,useAsyncAction}.ts
    └── features/
        ├── dashboard/      # 工作台
        ├── projects/
        ├── documents/
        ├── requirements/
        ├── testpoints/
        ├── testcases/
        └── ai-config/
```

### 9.3 路由/页面
| 路径            | 页面     | 核心                                       |
| --------------- | -------- | ------------------------------------------ |
| `/`             | 工作台   | 项目概览、资产统计、最近操作               |
| `/projects`     | 项目列表 | CRUD、搜索、统计                           |
| `/projects/:id` | 项目详情 | 文档/需求/测试点/用例入口                  |
| `/documents`    | 文档中心 | 上传、预览、解析状态、版本、重新解析、删除 |
| `/requirements` | 需求分析 | 需求树、规则、证据、待确认、编辑审核、删除 |
| `/testpoints`   | 测试点   | 列表、分类、审核、编辑、删除、部分重生成   |
| `/testcases`    | 用例     | 列表、详情、编辑、审核、删除、导出 Excel   |
| `/ai-config`    | AI 配置  | 模型/Key/连接测试/Prompt/调用日志          |

### 9.4 分批
- F1 脚手架 + 布局/路由 + 项目 + 文档
- F2 需求分析（树/规则/证据/待澄清/审核/删除）
- F3 测试点 + 功能用例 + Excel 导出
- F4 AI 配置（含调用日志）
- F5 工作台统计/打磨

---

## 10. 测试计划

### 10.1 后端
| 测试文件【新增】                       | 覆盖                                                         |
| -------------------------------------- | ------------------------------------------------------------ |
| `tests/test_project.py`                | 项目 CRUD、删除影响统计、隔离、归档软删                      |
| `tests/test_requirement_analysis.py`   | 分块、抽取（mock LLM）、三态、evidence、待澄清、upsert 保护、dry_run、删除、新版本不覆盖已审核 |
| `tests/test_requirement_testpoints.py` | 需求→测试点、多对多、指纹去重、审核、删除、重生成保护        |
| `tests/test_functional_cases.py`       | 功能用例结构、版本、审核、删除、重复生成保护、失败不落正式用例 |
| `tests/test_excel_export.py`           | 列定义、路径限制、软删除排除、token/敏感不写入               |
| `tests/test_ai_config.py`              | Key 加密、不回传、连接测试（mock）、prompt CRUD、调用日志分页 |
| `tests/test_migrations_0005_0006.py`   | 空库/旧库升级、回填（含 requirement_id/module_name）、downgrade |
| 更新 `tests/test_ingest*.py`           | project_id 关联、软删除过滤                                  |

Mock 策略：沿用 `tests/llm_e2e.py` 的本地 OpenAI 兼容 mock，按 prompt 返回需求/测试点/用例 JSON；失败分支返回非法 JSON 验证不落正式用例。

### 10.2 端到端（人资 SaaS 样例）
上传 PRD → 需求分析（员工入职/审批/账号/状态 + “审批通过才能建账号”）→ 证据三态 → 测试点 → 功能用例 → 审核 → Excel 导出；关库重启后数据仍在；再次生成不覆盖已审核资产；测试点/用例删除后列表与导出均不可见。

### 10.3 回归
现有 43 个单测 + e2e + export + llm_e2e 必须全绿；`api_spec_id` nullable、TestCase 扩展、Document 软删除需专项回归。

---

## 11. PRD 验收对照

| #    | PRD 验收      | 本计划对应                             |
| ---- | ------------- | -------------------------------------- |
| 1    | 项目创建      | Project CRUD                           |
| 2    | 文档导入      | 文档中心（复用摄取）                   |
| 3    | 需求分析      | requirement pipeline                   |
| 4    | 需求证据/三态 | Evidence + reasoning_type + quote 校验 |
| 5    | 需求→测试点   | requirement_rules + 多对多             |
| 6    | 功能用例      | functional.py                          |
| 7    | 人工审核编辑  | PATCH + ReviewRecord + 删除            |
| 8    | 重启持久化    | SQLite + 迁移                          |
| 9    | 重新生成保护  | 指纹/锁定/manual_edited                |
| 10   | Excel 导出    | excel_export（排除软删除）             |

---

## 12. 交付批次与 DOD

| 批次 | 内容                                                         | DOD                                                          |
| ---- | ------------------------------------------------------------ | ------------------------------------------------------------ |
| P1A  | 现状盘点 + 模型 + 迁移 0005/0006 + 默认项目回填              | 盘点清单确认；迁移三测通过；现有 43 单测 + e2e 全绿；旧数据无丢失 |
| P1B  | 需求分析（分块/抽取/三态/证据校验/审核/删除）+ API + mock 测试 | mock 抽取测试通过；unknown→needs_review；dry_run 一致；删除返回影响 |
| P1C  | 需求测试点（含审核/删除/重生成）+ 功能用例（含保护/删除）+ Excel | 多对多/去重/保护；用例结构校验；重复生成不覆盖已审核；Excel 可打开 |
| P1D  | AI 配置中心（加密/连接测试/Prompt/调用日志）                 | Key 不回传；连接测试 mock；prompt CRUD；调用日志可查         |
| P1E  | 前端工作台 F1–F5                                             | 浏览器完成 PRD 主链路，无前端 mock 数据                      |

每批交付需输出：文件清单、迁移、API、测试命令与结果、遗留、验收结论；P1A 额外输出“现状差异与未破坏现有接口”说明。

---

## 13. 风险与缓解

| 风险                                   | 缓解                                                         |
| -------------------------------------- | ------------------------------------------------------------ |
| `api_spec_id` 改 nullable 影响既有查询 | 文档点仍按 api_spec 过滤；需求点 api_spec_id=NULL 自动排除；专项回归 |
| 需求抽取质量依赖 LLM                   | prompt 约束 + 三态 + 证据 + quote 校验 + unknown→needs_review；mock+真实双测 |
| 资产扩展导致 TestCase 形态混淆         | `case_type` 区分；接口用例逻辑不变                           |
| 多对多引入复杂度                       | 统一审核/指纹复用 TestPoint；主需求同步写关联                |
| 功能用例重复生成覆盖已审核             | upsert 前判定 status/locked/manual_edited                    |
| 前端工作量大                           | F1–F5 分批，先主链路                                         |
| 文档/项目删除误伤                      | 软删除+影响确认，不物理删下游                                |

---

## 14. 待审查清单（请你逐条确认/修改）

- [ ] D1 以 PRD V1.0 为主线，接口/执行降级 V1.1+（OpenAPI 文档不进需求分析）
- [ ] D2 功能用例扩展 TestCase（而非新建 FunctionalCase 表）
- [ ] D3 需求测试点=扩展 TestPoint + RequirementTestPoint 多对多（requirement_id 为主需求）
- [ ] D4 允许 `test_point.api_spec_id` 改为 nullable
- [ ] D5 现有数据回填「默认项目」
- [ ] D6 AI Key 平台内 Fernet 加密（key 派生）、不回传
- [ ] D7 前端现在启动、F1–F5 分批
- [ ] D8 长任务同步 + 轮询，不做队列
- [ ] D9 文档软删除 + 影响确认
- [ ] D10 需求抽取分块 + LLM，不做 RAG
- [ ] D11【v1.1】项目/需求/测试点/用例统一默认软删除/归档
- [ ] D12【v1.1】文档新版本分析不覆盖已审核需求
- [ ] 数据模型字段是否需增删
- [ ] API 命名/风格是否需调整
- [ ] Excel 列是否需增删
- [ ] 实施批次是否按 P1A–P1E

---

## 15. 变更记录
| 版本 | 日期       | 说明                                                         |
| ---- | ---------- | ------------------------------------------------------------ |
| v1   | 2026-11-25 | 初稿，待审查                                                 |
| v1.1 | 2026-11-25 | 补测试点/需求/用例删除与审核 API、功能用例重复生成保护、Document 软删除字段、AI 调用日志、Evidence quote 校验、迁移回填、P1A 现状盘点、文档新版本策略、Fernet key 派生 |
