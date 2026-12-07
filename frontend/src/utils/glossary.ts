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
    action: "不参与生成/执行/导出；重新生成或人工确认后可恢复",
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
    hint: "AI 初始产出，尚未进入复核",
    action: "复核后决定通过或驳回",
  },
  approved: {
    key: "approved",
    label: reviewLabel("approved"),
    hint: "人工确认通过并锁定，重新生成不会覆盖",
    action: "已通过资产受保护",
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
    hint: "从近期 AI 产出中自动抽几条人工看质量（随机 / 风险 / 盲审）",
    action: "用于日常质量抽查",
  },
  calibration: {
    key: "calibration",
    label: "AI 评审校准",
    hint: "人工抽查满 20 条后，AI 评审的结论才计入统计",
    action: "积累人工复核样本以校准",
  },
  regression_constraint: {
    key: "regression_constraint",
    label: "回归检查规则",
    hint: "防止缺陷复发的短规则（必须包含 / 不得包含 / 须可追溯）",
    action: "缺陷回灌后自动复查",
  },
  fuzz: {
    key: "fuzz",
    label: "接口模糊测试",
    hint: "自动构造异常参数探测接口问题",
  },
  golden: {
    key: "golden",
    label: "金标数据集",
    hint: "人工确认的标准答案样本，用于对照评测 AI 产出质量",
    action: "评测时作为参照基准",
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
    action: "人工修改/复核后自动锁定",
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
    hint: "接口用例中对响应的校验条件",
    action: "定义接口是否通过",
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
};

/** 取术语（先查闭合枚举，再查概念）。 */
export function term(key: string): Term | undefined {
  return ENUM_TERMS[key] || CONCEPTS[key];
}

/** 全部术语（帮助抽屉用）。 */
export function allTerms(): Term[] {
  return [...Object.values(ENUM_TERMS), ...Object.values(CONCEPTS)];
}
