// 首次推荐、后续开始和切换项目使用同一优先顺序。
export const evaluationTargets = [
  { key: "functional_testcase", label: "功能用例", guide: "先找出步骤缺失、预期含糊或可能重复的用例。" },
  { key: "api_testcase", label: "接口用例", guide: "核对接口契约与断言，不向业务接口发送请求。" },
  { key: "testpoint", label: "测试点", guide: "检查关联的需求和预期行为是否清晰、可验证。" },
  { key: "requirement", label: "需求", guide: "检查描述是否完整、引用的原文能否找到。" },
];

export type TargetCounts = Record<string, number | undefined>;

// 获取失败不等于零，尤其不能因为一次查询失败就悄悄换掉用户选择的类型。
export function preferredEvaluationTarget(preferred: string, counts: TargetCounts) {
  if (counts[preferred] !== 0) return preferred;
  return evaluationTargets.find(item => (counts[item.key] ?? 0) > 0)?.key ?? preferred;
}

export async function countEvaluationTargets(
  read: (key: string) => Promise<{ total: number }>,
  onlyCases = false,
): Promise<TargetCounts> {
  const keys = evaluationTargets.map(t => t.key).filter(key => !onlyCases || key.endsWith("_testcase"));
  const rows = await Promise.allSettled(keys.map(key => read(key)));
  return Object.fromEntries(keys.map((key, index) => {
    const row = rows[index];
    return [key, row.status === "fulfilled" ? row.value.total : undefined];
  }));
}
