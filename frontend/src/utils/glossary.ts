/**
 * 术语词典（跨页面术语解释）：回答「是什么 / 为什么 / 怎么处理」。
 *
 * 与 labels.ts 分工（单一事实来源，防止双源漂移）：
 *   - labels.ts = 内部枚举码 → 用户短文案 + 取值函数（唯一权威）；
 *   - glossary.ts = 术语解释 / 处理建议（hint/action），label 从 labels.ts 取值。
 * 依赖方向：glossary → labels（单向），禁止反向。
 *
 * 命名空间：
 *   - ENUM_TERMS：key = 后端枚举值（闭合集合），解释状态 / 依据类术语；
 *   - CONCEPTS：key = 概念 id，解释跨页面业务概念。
 */

import { reviewLabel, reasoningLabel } from "./labels";

export interface Term {
  key: string;
  label: string;
  hint: string;
  action?: string;
}

/** 闭合枚举术语：状态 / 依据类（key 与后端枚举值一致）。 */
export const ENUM_TERMS: Record<string, Term> = {
  stale: {
    key: "stale",
    label: "已失效",
    hint: "原依据（文档/需求）已更新、被合并或重新分析后不再存在，系统自动作废并保留可追溯",
    action: "先核对新原文。恢复只作用于当前记录，下游要逐条核对，必要时再生成。",
  },
  needs_review: {
    key: "needs_review",
    label: reviewLabel("needs_review"),
    hint: "AI 产出需要你确认（依据不足 / 推断 / 覆盖不足等）",
    action: "通过=认可并锁定；驳回=标记不可用",
  },
  draft: {
    key: "draft",
    label: reviewLabel("draft"),
    hint: "已保存初稿，尚未由人决定是否采纳。",
    action: "在「未审（含草稿）」中查找。核对依据再决定通过或驳回。",
  },
  approved: {
    key: "approved",
    label: reviewLabel("approved"),
    hint: "人工确认通过并锁定，重新生成不会覆盖",
    action: "可以继续下游设计。用例通过后还要单独核实执行结果。",
  },
  rejected: {
    key: "rejected",
    label: reviewLabel("rejected"),
    hint: "人工判定不可用，不被自动重新生成覆盖",
    action: "可在详情查看驳回原因",
  },
  generated: {
    key: "generated",
    label: reviewLabel("generated"),
    hint: "AI 已生成、尚未人工确认（历史状态，当前新产出不再使用此值）",
    action: "复核后决定通过或驳回",
  },
  explicit: {
    key: "explicit",
    label: reasoningLabel("explicit"),
    hint: "文档原文有明确依据，结论附有原文引文",
    action: "可直接复核",
  },
  inferred: {
    key: "inferred",
    label: reasoningLabel("inferred"),
    hint: "原文未直说，AI 按上下文推断，需人工确认",
    action: "复核确认后再通过",
  },
  unknown: {
    key: "unknown",
    label: reasoningLabel("unknown"),
    hint: "原文信息不足，AI 无法判断",
    action: "补充需求信息或驳回后重新分析",
  },
};

/** 跨页面概念术语。 */
export const CONCEPTS: Record<string, Term> = {
  quality_flow: {
    key: "quality_flow", label: "执行与质量切换",
    hint: "覆盖报告按需求查看执行证据。质量检查核对需求、测试点和功能用例的内容与关联。切换时保留项目。",
    action: "从「追溯」点「查看这条需求的质量问题」，查看最近一份全部资产报告中的关联问题。没有匹配问题时仍要核对报告范围和时间。",
  },
  quality_history: {
    key: "quality_history", label: "查历史报告",
    hint: "「新检查」用于下次检查。「正在查看」标明本份报告的项目、范围和时间。一条需求可能对应多条问题。",
    action: "按报告编号或检查范围跨页查找，点「查看」打开。「不限范围」包含各类报告。「全部资产」只查一起检查三类资产的报告。",
  },
  review_checklist: {
    key: "review_checklist", label: "预览待办",
    hint: "跨页列出当前筛选中的待办。覆盖清单还保留检查通过但有未审设计的需求。质量清单按已保存明细生成，包含暂缓和待复查标记。",
    action: "核对范围和条数后复制或下载。默认不带业务标题。勾选更多内容后请检查敏感信息。需要按构建交付时请打开「本次测试报告」。",
  },
  quality_recheck: {
    key: "quality_recheck", label: "按原范围复查",
    hint: "依据原报告中的项目和资产类型重查当前内容。原报告保持不变，暂缓和已处理标记只保存在本机。",
    action: "点「查找问题」，输入编号后回车定位。标为「已处理待复查」后按原范围复查。未再报出仍需核对原件。",
  },
  api_request: {
    key: "api_request", label: "编辑接口请求",
    hint: '参数显示值的类型。false 为布尔值，"false" 为文本。请求头按文本发送。请求体可选 JSON 或原始文本。JSON 字符串保留双引号。同一对象不能有重复字段，可点“定位问题”修改。',
    action: "修改后核对类型和变量来源，保存后单独复核。版本历史中回滚会产生新版本，若其他页已先修改，请核对最新内容。",
  },
  design_queue: {
    key: "design_queue", label: "未审（含草稿）",
    hint: "一起看草稿、待复核和已生成的记录。能直接审核的算「可复核」，要先处理的问题会单列。",
    action: "选「仅看待复核」会隐藏草稿。点「看全部状态」找已处理的内容，项目和来源不变。",
  },
  design_blocked: {
    key: "design_blocked", label: "需处理",
    hint: "当前记录缺依据、存在冲突或已经失效。连续复核会先跳过它。",
    action: "展开「需处理」查看原因。先处理来源或补充依据，再回来复核。",
  },
  design_source: {
    key: "design_source", label: "按来源继续设计",
    hint: "步骤条标出当前页。切换步骤会保留项目、来源和已筛选的测试点，勾选的行只在当页有效。",
    action: "从文档开始，或在需求页粘贴几句话。跟着「下一步」复核，审批结果由你决定。",
  },
  design_conflict: {
    key: "design_conflict", label: "另一页改过内容",
    hint: "旧页面看到的内容或选中范围已经变化，本次提交没有生效。",
    action: "重读提示中的改动。批量操作需重新勾选。编辑时先点「另页查看最新版」，复制要保留的文字再重新打开。",
  },
  design_export: {
    key: "design_export", label: "Excel 导出范围",
    hint: "未勾选时，检查当前来源范围所有页的有效已审用例，可能含历史记录。勾选后只检查所选项。",
    action: "预览时核对数量和编号。来源未审会有批注。内容过长时，按提示核对用例和字段。准备单待答和原文待核对分开看。",
  },
  worksheet_blocked: {
    key: "worksheet_blocked", label: "受阻与未验证",
    hint: "未验证包括还没做和因条件不够而受阻的项目。受阻不计为通过。",
    action: "在人工核验单写明卡在哪里，填写证据代号和记录人，确认环境。补齐条件后再测。",
  },
  api_selection: {
    key: "api_selection", label: "接口精确选例",
    hint: "最多选 200 条，任一项不可执行都会整批阻断。临时选例保留 2 小时。常用组合保存在本机，复用时核对版本与环境。",
    action: "独立用例可复测失败与异常。顺序业务链保留前置和重复步骤。用「移至」输入步号，选错可「撤销上一步」。执行前核对顺序及变量来源。",
  },
  content_hash: {
    key: "content_hash",
    label: "内容指纹",
    hint: "内容相同则指纹相同，用于判断文档是否真的改过、是否重复上传",
  },
  generation_batch: {
    key: "generation_batch",
    label: "生成批次",
    hint: "一次 AI 批量生成产生的那批资产（如「批次 #12」）",
    action: "按批次溯源生成结果",
  },
  sampling: {
    key: "sampling",
    label: "抽样复核",
    hint: "从近 7 天的需求和测试点抽查草稿、待复核项，另选需求先读原文。",
    action: "在「抽检与回归」确认本周计划，点「开始复核」逐条检查。规则通过的样本也要人工核实。",
  },
  calibration: {
    key: "calibration",
    label: "AI 评审校准",
    hint: "同项目、对象类型、模型和提示词版本的有效人机对照达到门槛，才显示该组已校准；AI 线索仍不直接决定质量结论",
    action: "在详细口径中查看可比较样本、一致率和分组结果",
  },
  regression_constraint: {
    key: "regression_constraint",
    label: "回归检查规则",
    hint: "防止缺陷复发的短规则（必须包含 / 不得包含 / 须可追溯）",
    action: "先保存规则草稿，再到「抽检与回归」确认启用，点「检查已确认规则」。",
  },
  fuzz: {
    key: "fuzz",
    label: "接口模糊测试",
    hint: "自动构造异常参数探测接口问题",
  },
  golden: {
    key: "golden",
    label: "参考基准（金标数据集）",
    hint: "这里保存已审核通过的有效用例快照，作为之后比较的参考。",
    action: "在「参考基准」查看快照或发起对照。相同用例更新后，可从报告复测并查看差异。",
  },
  evaluation_review: {
    key: "evaluation_review",
    label: "评测复核",
    hint: "核实规则或模型指出的问题。选「暂时无法判断」后仍在待办里，不影响正式资产的审核。",
    action: "从「继续复核」或「全部待办」打开历史报告的样本。核对来源后点「返回样本」，继续原来的复核。",
  },
  drift: {
    key: "drift",
    label: "漂移",
    hint: "当前产出与参考基准逐项对比的差异",
    action: "在评测报告中定位差异",
  },
  chunk: {
    key: "chunk",
    label: "文档分段",
    hint: "按章节把文档切成的分析单元",
    action: "分析断点续跑的最小单位",
  },
  checkpoint: {
    key: "checkpoint",
    label: "分析断点",
    hint: "已成功分析的分段进度，中断后可从上次进度继续",
    action: "中断后可断点恢复",
  },
  project_archive: {
    key: "project_archive",
    label: "项目归档",
    hint: "项目及其资产从活动列表移除，源码扫描配置清除，历史执行记录保留。",
    action: "在项目管理中先核对各类资产数量，确认归档后界面内无法撤销。",
  },
  evaluation_selection: {
    key: "evaluation_selection",
    label: "批量选取与随机抽取",
    hint: "先选项目和评测对象。可搜索全部有效候选，直接输入数字可按编号精确查找。翻页或更换关键词时保留勾选。",
    action: "整批检查可点全选。只查 200 条时把抽取数设为 200，点「随机抽取」再核对已选。超过 500 条可按组分别执行。",
  },
  evaluation_recheck: {
    key: "evaluation_recheck",
    label: "用当前产出复测",
    hint: "固定原报告中的对象，重新读取当前版本，仅执行规则检查。保留原报告和参考答案。",
    action: "保存修改后返回原报告，点「用当前产出复测」。展开「逐条查看变化」，点标题看改前与改后。规则版本不同不能直接比较。",
  },
  evaluation_basis: {
    key: "evaluation_basis",
    label: "规则结果与用例依据",
    hint: "规则检查用例内容。依据标注明确了用例是来自原文、AI 推断，还是缺少明确依据。两者分别记录。",
    action: "在报告中点「核实依据」逐条对照原文。信息不足时选择「暂时无法判断」，后续可从待办继续。",
  },
  evaluation_document: {
    key: "evaluation_document",
    label: "按文档评测",
    hint: "功能用例按测试点和需求归属筛选，接口用例按接口定义所属文档筛选。",
    action: "先选项目和文档，再核对范围总数与实际取样数。失效或已删除的目标不参与。",
  },
  soft_delete: {
    key: "soft_delete",
    label: "删除（软删除）",
    hint: "列表不再显示，数据保留可追溯；界面内不可撤销",
    action: "删除前请确认",
  },
  priority: {
    key: "priority",
    label: "优先级 P0–P3",
    hint: "P0 最高（必测）→ P3 最低",
    action: "用于排序与执行范围筛选",
  },
  confidence: {
    key: "confidence",
    label: "可信度",
    hint: "综合依据类型 / 复核状态 / 失效情况对 AI 产出的可靠性标记",
    action: "低可信度优先复核",
  },
  evidence: {
    key: "evidence",
    label: "原文依据（引文）",
    hint: "从需求原文逐字摘录的支撑句子",
    action: "用于核对 AI 结论是否忠于原文",
  },
  downstream: {
    key: "downstream",
    label: "生成结果",
    hint: "由当前资产生成的下一级资产（需求→测试点→用例）",
    action: "查看生成链路",
  },
  locked: {
    key: "locked",
    label: "已锁定",
    hint: "锁定后 AI 重新生成不会覆盖内容",
    action: "通过后锁定。人工改写和已驳回的内容也受保护，具体锁定状态以详情为准。",
  },
  version: {
    key: "version",
    label: "内容版本",
    hint: "内容版本，每次修改/重新生成 +1，可回滚到历史版本",
    action: "在版本历史中回滚",
  },
  assertion: {
    key: "assertion",
    label: "期望校验（断言）",
    hint: "断言用来核对响应是否符合预期。状态码通过只说明符合这项检查，订单状态、金额或数量需要另行核对。",
    action: "预演指出配置错误时，点「核对用例」修正对应断言。已通过的用例修改后需重新复核，再返回原范围预演。执行中的详情可以断线重连。",
  },
  module: {
    key: "module",
    label: "业务模块",
    hint: "AI 按文档章节/接口分组推断，可手动编辑",
    action: "用于组织需求",
  },
  idempotency: {
    key: "idempotency",
    label: "幂等",
    hint: "重复提交不重复处理",
  },
  auth: {
    key: "auth",
    label: "鉴权",
    hint: "登录 / 身份认证相关校验",
    action: "覆盖越权访问场景",
  },
  enum_value: {
    key: "enum_value",
    label: "枚举",
    hint: "字段枚举值覆盖校验",
    action: "覆盖合法/非法枚举值",
  },
  boundary: {
    key: "boundary",
    label: "边界",
    hint: "边界值测试（最小值 / 最大值 / 临界）",
    action: "覆盖边界场景",
  },
  recovery: {
    key: "recovery",
    label: "容错恢复",
    hint: "异常后系统可恢复 / 重试",
    action: "覆盖异常恢复场景",
  },
  blind_review: {
    key: "blind_review",
    label: "盲审样本",
    hint: "先自己读原文，再看 AI 产出，避免先入为主",
    action: "用于客观评判 AI 质量",
  },
  rule_refs: {
    key: "rule_refs",
    label: "规则关联",
    hint: "测试点关联的业务规则编号",
    action: "追溯测试点覆盖了哪些规则",
  },
  prompt_version: {
    key: "prompt_version",
    label: "AI 抽取规则版本",
    hint: "生成该资产时使用的 AI 提示词版本",
    action: "用于追溯产出所用规则",
  },
  test_preparation: {
    key: "test_preparation",
    label: "需求测试准备单",
    hint: "评审前从短需求整理原文、问题、答复、核心场景、数据和开发自测。保存后是独立待复核需求。",
    action: "填写答复后查看影响，按需采纳口径、自测和预期。补充只贴增量，改版贴全文，核对同一输入的变化。旧用例与本次结果分开保留。",
  },
  fixture_batch: {
    key: "fixture_batch",
    label: "隔离样本",
    hint: "只在本机生成有批次归属的合成数据，可模拟中断、恢复和清理。不会触碰真实业务系统。",
    action: "打开已存准备单点「一键准备隔离数据」。从「数据记录」找回中断批次。确认剩余零条，另行处理下载的副本。",
  },
  ci_handoff: {
    key: "ci_handoff",
    label: "CI 选测与回执",
    hint: "按已核实范围交接独立只读接口的编号、版本与数字构建号。历史结果不能代替当次测试。",
    action: "在回归建议里展开 CI 选测与回执，核对范围并导出。用已映射的隔离测试运行后，导入对应计划的回执。失败、跳过或缺项均需复核。回执未认证，不计入平台实测。",
  },
  change_review: {
    key: "change_review",
    label: "变更回归",
    hint: "按本项目需求、接口或文件差异推荐检查。人工核验单另存本次构建的准备、实测与清理记录。",
    action: "选具体项目，在需求覆盖报告打开变更回归。核验单可挑选历史设计。核对回归建议后可一次追加推荐项。相同检查允许手动补选，历史失败不能证明本版有缺陷。",
  },
  failure_triage: {
    key: "failure_triage", label: "失败排查",
    hint: "从一次失败的具体步骤或接口结果查证。同类历史可以帮你找到线索，只有人工确认才能关联已有缺陷。",
    action: "在执行详情点「排查失败」。先核对原件、版本和环境。Web 定位建议需要重新验证唯一性，带入编辑器后还须保存、审核、复测。",
  },
  delivery_report: {
    key: "delivery_report", label: "本次测试报告",
    hint: "按项目、构建和部署环境汇总所选证据。同一业务行为的所有来源均通过，才计为一项通过。",
    action: "在需求覆盖报告选定项目，核对人工核验单、接口清单和 Web 套件。复核实测与清理结果，再下载报告或复制补测清单。",
  },
  coverage_report: {
    key: "coverage_report",
    label: "需求覆盖报告",
    hint: "有已审用例的需求仍可能有未审测试点、未审用例或未做的验证。",
    action: "先看建议下一步，或按模块、状态或完整编号筛选。点「逐条核对缺口」跨页核对执行证据。返回时保留筛选。生成、审核和执行仍需人工确认。",
  },
  coverage_state: {
    key: "coverage_state",
    label: "覆盖状态",
    hint: "先查失败和部分失败，再核对复跑、缺证和未执行项。无测试点、无用例或待审核的需求需先补设计。检查通过仅说明已关联检查的当前证据通过。",
    action: "展开「测试设计链与覆盖分布」或点击明细状态标签筛选。项目有通过证据时仍需核对实际业务、版本和环境。",
  },
  coverage_uncovered: {
    key: "coverage_uncovered",
    label: "未覆盖（无用例）",
    hint: "需求下没有任何用例（包括没有测试点的情况）；有用例但还没有已审可用用例的，另算「待审核」",
    action: "用状态/模块筛选缩小范围，到 AI 需求分析或测试点管理补齐",
  },
};

/** 取术语（先查闭合枚举，再查概念）。 */
export function term(key: string): Term | undefined {
  return ENUM_TERMS[key] || CONCEPTS[key];
}

/** 全部术语（帮助抽屉用）。 */
export function allTerms(): Term[] {
  return [...Object.values(ENUM_TERMS), ...Object.values(CONCEPTS)];
}

/**
 * 帮助面板的分组（产品视角，不暴露内部字段名）。
 * 分组只决定「在哪里找到它」，术语解释仍以 ENUM_TERMS/CONCEPTS 为单一事实来源。
 */
export type TermGroup =
  | "审核与状态"
  | "AI 依据"
  | "文档与解析"
  | "测试资产"
  | "接口测试"
  | "Web 自动化"
  | "评测与质量"
  | "其他";

export const TERM_GROUP_ORDER: TermGroup[] = [
  "审核与状态",
  "AI 依据",
  "文档与解析",
  "测试资产",
  "接口测试",
  "Web 自动化",
  "评测与质量",
  "其他",
];

export const TERM_GROUP_HINT: Record<TermGroup, string> = {
  审核与状态: "资产走到哪一步，决定能不能生成、执行或导出",
  "AI 依据": "AI 结论的依据强弱，决定优先复核谁",
  文档与解析: "文档怎么切分、怎么追溯、怎么判断是否重复",
  测试资产: "需求 → 测试点 → 用例的生成链路与保护规则",
  接口测试: "接口用例的校验维度、鉴权与执行安全",
  "Web 自动化": "浏览器冒烟测试的环境、场景、执行与证据",
  评测与质量: "抽样、金标、校准与缺陷回灌",
  其他: "跨模块的通用概念",
};

const TERM_GROUP_BY_KEY: Record<string, TermGroup> = {
  stale: "审核与状态",
  design_queue: "审核与状态",
  design_blocked: "审核与状态",
  design_source: "测试资产",
  design_conflict: "审核与状态",
  design_export: "测试资产",
  worksheet_blocked: "评测与质量",
  needs_review: "审核与状态",
  draft: "审核与状态",
  approved: "审核与状态",
  rejected: "审核与状态",
  generated: "审核与状态",
  explicit: "AI 依据",
  inferred: "AI 依据",
  unknown: "AI 依据",
  confidence: "AI 依据",
  evidence: "AI 依据",
  prompt_version: "AI 依据",
  content_hash: "文档与解析",
  chunk: "文档与解析",
  checkpoint: "文档与解析",
  version: "文档与解析",
  project_archive: "测试资产",
  evaluation_selection: "评测与质量",
  evaluation_recheck: "评测与质量",
  evaluation_basis: "评测与质量",
  evaluation_document: "评测与质量",
  soft_delete: "文档与解析",
  module: "文档与解析",
  downstream: "测试资产",
  priority: "测试资产",
  locked: "测试资产",
  generation_batch: "测试资产",
  rule_refs: "测试资产",
  api_selection: "接口测试",
  api_request: "接口测试",
  quality_flow: "评测与质量",
  quality_history: "评测与质量",
  review_checklist: "评测与质量",
  quality_recheck: "评测与质量",
  assertion: "接口测试",
  auth: "接口测试",
  idempotency: "接口测试",
  enum_value: "接口测试",
  boundary: "接口测试",
  recovery: "接口测试",
  fuzz: "接口测试",
  e2e_module: "Web 自动化",
  e2e_environment: "Web 自动化",
  e2e_sandbox: "Web 自动化",
  e2e_scenario: "Web 自动化",
  e2e_write: "Web 自动化",
  e2e_cleanup: "Web 自动化",
  e2e_suite: "Web 自动化",
  e2e_run: "Web 自动化",
  e2e_discovery: "Web 自动化",
  e2e_wait_for: "Web 自动化",
  e2e_variables: "Web 自动化",
  golden: "评测与质量",
  evaluation_review: "评测与质量",
  drift: "评测与质量",
  sampling: "评测与质量",
  calibration: "评测与质量",
  regression_constraint: "评测与质量",
  blind_review: "评测与质量",
  test_preparation: "评测与质量",
  fixture_batch: "评测与质量",
  ci_handoff: "评测与质量",
  change_review: "评测与质量",
  failure_triage: "评测与质量",
  delivery_report: "评测与质量",
  coverage_report: "评测与质量",
  coverage_state: "评测与质量",
  coverage_uncovered: "评测与质量",
};

export function termGroup(key: string): TermGroup {
  return TERM_GROUP_BY_KEY[key] || "其他";
}

/**
 * 搜索同义词（只用于检索，不展示）。
 * 用户常用「待审核 / 作废 / 指纹」等说法，不必记住内部字段或标准术语。
 */
export const TERM_ALIASES: Record<string, string[]> = {
  stale: ["作废", "过期", "失效"],
  assertion: ["接口断言", "业务断言", "核对用例"],
  api_selection: ["复测整条业务链", "接口组合", "重排", "上移", "下移"],
  api_request: ["请求体", "字符串", "变量与响应提取", "撤销修改", "原始文本", "重复字段", "定位问题"],
  quality_flow: ["跨页返回", "同一需求", "返回需求覆盖报告", "查看需求覆盖"],
  quality_history: ["旧报告", "按编号查找", "仅需求", "仅功能用例"],
  review_checklist: ["待办清单", "下载文本", "复制清单", "截断"],
  quality_recheck: ["暂缓", "仍有", "本次未发现", "待核实"],
  design_queue: ["待审", "找不到草稿", "未审核", "待办"],
  design_blocked: ["不可通过", "跳过", "暂停"],
  design_source: ["流程条", "下一条需求", "PRD", "进度"],
  design_conflict: ["保存冲突", "旧版", "并发", "409", "另一窗口"],
  design_export: ["下载", "导出所选", "本批", "跨页", "超长"],
  evaluation_review: ["暂挂", "返回样本", "继续复核"],
  worksheet_blocked: ["未做", "受阻", "证据代号"],
  needs_review: ["待审核", "需确认", "待处理"],
  draft: ["未审核", "初稿"],
  approved: ["通过", "已通过"],
  rejected: ["驳回", "不可用"],
  explicit: ["明确", "原文"],
  inferred: ["推断"],
  unknown: ["信息不足", "未知"],
  content_hash: ["指纹", "哈希"],
  chunk: ["分段", "切片"],
  checkpoint: ["断点", "续跑"],
  soft_delete: ["删除", "回收"],
  confidence: ["可靠", "可信"],
  evidence: ["引文", "依据"],
  evaluation_selection: ["随机抽取", "分组选取", "全选", "批量", "500", "200"],
  evaluation_recheck: ["复测", "改后", "对照"],
  evaluation_basis: ["依据不足", "核实依据"],
  golden: ["金标", "标准答案"],
  calibration: ["校准", "门槛"],
  e2e_sandbox: ["隔离", "沙箱"],
  e2e_write: ["写操作"],
  e2e_cleanup: ["收尾"],
  e2e_wait_for: ["等待", "同步点"],
  ci_handoff: ["CI", "持续集成", "选测", "回执", "pytest", "回归推荐"],
  fixture_batch: ["隔离数据", "造数", "清理", "恢复初态", "模拟中断"],
  test_preparation: ["评审", "补充需求", "完整改版", "开发自测", "准备单", "答复影响", "沿用", "新旧对照"],
  change_review: ["人工核验单", "影响分析", "数据准备", "清理记录", "挑选历史设计", "回归建议", "只读建议"],
  failure_triage: ["失败分析", "缺陷关联", "历史缺陷", "定位器修复", "排查失败"],
  delivery_report: ["补测清单", "测试报告", "复核证据"],
  coverage_report: ["覆盖报告", "需求覆盖", "覆盖诊断"],
  coverage_state: ["覆盖到哪", "覆盖到哪一步", "断点"],
  coverage_uncovered: ["未覆盖", "覆盖率", "缺口"],
};


/** Web 测试模块概念（帮助与术语抽屉自动收录）。 */
export const E2E_CONCEPTS: Record<string, Term> = {
  e2e_module: {
    key: "e2e_module",
    label: "Web 冒烟测试",
    hint: "用真实浏览器自动执行核心业务流程（点击、输入、跳转），验证「看起来正常」之外的真实交互：按钮是否真的生效、数据是否真的保存、刷新后是否还在",
    action: "上手四步：配置测试环境 → 编写/发现场景 → 组成套件 → 执行看报告",
  },
  e2e_environment: {
    key: "e2e_environment",
    label: "测试环境（Web）",
    hint: "被测网站的地址与访问方式（浏览器会自动打开它执行测试）",
    action: "被测系统是平台自己时，用沙箱脚本一键启动，地址填 http://127.0.0.1:8100",
  },
  e2e_sandbox: {
    key: "e2e_sandbox",
    label: "沙箱模式（Web 测试）",
    hint: "环境的「沙箱模式」开关：开启后允许执行会修改数据的场景。沙箱 = 与正式数据隔离的独立实例，测试随便改不影响正式数据",
    action: "会修改数据的场景只能跑在开启沙箱模式的环境上，保护真实数据",
  },
  e2e_scenario: {
    key: "e2e_scenario",
    label: "测试场景（Web）",
    hint: "一次完整浏览器操作的流程：每一步做什么（打开页面/点击/输入），以及每一步验证什么（文本、数量、网址等断言）",
    action: "每个场景至少要有一个验证步骤，通过审核后才会被执行",
  },
  e2e_write: {
    key: "e2e_write",
    label: "会修改数据（场景标记）",
    hint: "场景中包含新增、删除、启用、禁用、恢复等会改变业务数据的操作，系统自动标记",
    action: "这类场景只能在「沙箱模式」环境执行，并且必须配置清理步骤",
  },
  e2e_cleanup: {
    key: "e2e_cleanup",
    label: "清理步骤",
    hint: "场景执行完成后自动执行的收尾操作（如删除测试数据），保证下一次执行不受上次残留影响；清理失败单独记录，不影响场景本身的判定",
    action: "会修改数据的场景必须配置清理步骤",
  },
  e2e_suite: {
    key: "e2e_suite",
    label: "测试套件（Web）",
    hint: "按前置、主体、清理的顺序安排场景。主体中的草稿和停用项会跳过，前置或清理未就绪将阻止执行。",
    action: "选择环境先看「执行前检查」。点击「去审核」逐条校对，保存并审核后返回原套件重新检查。",
  },
  e2e_run: {
    key: "e2e_run",
    label: "执行记录（Web）",
    hint: "单场景和套件执行后自动打开对应报告。已处理的场景包含跳过项，结束后再核对失败步骤、截图与清理结果。",
    action: "「重新加载报告」只读取记录。「重跑」创建新任务，可从新报告查看原报告。",
  },
  e2e_discovery: {
    key: "e2e_discovery",
    label: "智能发现（Web 测试）",
    hint: "扫描平台自己的前端源码，自动找出「页面按钮 → 处理逻辑 → 后端接口」的可测路径，帮你发现该测什么",
    action: "候选导入后是草稿：定位文案与验证断言需人工校对，通过审核才能执行；写操作候选强制人工确认",
  },
  e2e_wait_for: {
    key: "e2e_wait_for",
    label: "等待元素出现（同步点）",
    hint: "页面数据是异步加载的（打开页面 ≠ 内容渲染完成），在验证前等待目标元素出现，避免误判",
    action: "在断言前加一步「等待元素出现」",
  },
  e2e_variables: {
    key: "e2e_variables",
    label: "测试数据变量",
    hint: "步骤中可用 ${timestamp}（当前时间戳）与 ${random_string}（随机串）生成唯一测试数据，避免重复执行时数据冲突",
    action: "如项目名填「E2E项目${timestamp}」",
  },
};

// 注册进统一词典（term/allTerms 自动生效）
Object.assign(CONCEPTS, E2E_CONCEPTS);
