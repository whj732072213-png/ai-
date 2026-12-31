/** 与后端编号格式一致。标题中包含数字、井号或百分号时仍按完整文字查找。 */
export function parseEvaluationNumber(query: string) {
  const match = /^(?:(样本|用例|需求|测试点|任务|评测|报告|基准|文档|批次|sample|case|testcase|requirement|testpoint)(?=\s|编号|号|[#＃:：]))?\s*(?:编号|号)?\s*([#＃:：]?)\s*([0-9０-９]+)$/i.exec(query.trim());
  if (!match) return null;
  const labels: Record<string, string> = {sample:"样本", case:"用例", testcase:"用例", requirement:"需求", testpoint:"测试点"};
  const key = (match[1] || "").toLowerCase();
  const id = Number(match[3].normalize("NFKC"));
  return { id: Number.isSafeInteger(id) && id > 0 ? id : 0, label: labels[key] || key, legacy: ["#","＃"].includes(match[2]) };
}

export function matchesEvaluation(query: string, id: number, name: string, label: string) {
  const parsed = parseEvaluationNumber(query);
  if (parsed) return !!parsed.id && parsed.id === id && (!parsed.label || parsed.label === label);
  return name.toLowerCase().includes(query.trim().toLowerCase());
}

export function sampleNumberMatch(query: string, sampleId: number, ref: string | null) {
  const parsed = parseEvaluationNumber(query);
  if (!parsed || parsed.label || parsed.legacy || !parsed.id) return "";
  const [kind, number] = (ref || "").split(":");
  const original = Number(number) === parsed.id;
  const sample = sampleId === parsed.id;
  if (original && sample) return "两个编号均匹配";
  if (sample) return "匹配样本号";
  if (original) return kind === "requirement" ? "匹配需求编号" : kind === "testpoint" ? "匹配测试点编号" : "匹配用例编号";
  return "";
}

// null 表示尚未手填，undefined 表示用户暂时清空了输入。
export function drawSize(requested: number | null | undefined, total: number, limit: number) {
  if (requested === undefined || total <= 0) return undefined;
  const suggested = total > 200 ? 200 : Math.max(1, Math.min(10, Math.floor(total / 3)));
  return Math.min(requested ?? suggested, total, limit);
}

export function targetRefLabel(targetRef: string | null | undefined): string {
  const text = String(targetRef || "").trim();
  const matched = /^(requirement|testpoint|testcase|case|sample):(\d+)$/.exec(text);
  if (!matched) return text || "-";
  const labels: Record<string, string> = { requirement: "需求", testpoint: "测试点", testcase: "用例", case: "用例", sample: "样本" };
  return `${labels[matched[1]]} ${matched[2]}`;
}

// 旧任务名包含系统添加的来源编号。只转换与任务来源完全吻合的前缀，保留业务标题。
export function formatEvaluationScope(value: string, sourceRef?: string | null) {
  const [kind, id] = (sourceRef || "").split(":");
  if (!/^[1-9]\d*$/.test(id)) return value;
  if (kind === "run" && value === "当前版本复测 · #" + id) return "当前版本复测 · 原报告 " + id;
  const label = ({doc:"文档", requirement:"需求", generation_batch:"批次", dataset:"基准"} as Record<string, string>)[kind];
  if (!label) return value;
  const match = /^(对照|功能用例|接口用例|需求分析|需求测试点) · (批次 )?#(\d+) · (.+)$/.exec(value);
  if (!match || match[3] !== id || (kind === "dataset") !== (match[1] === "对照") ||
      (kind === "generation_batch") !== !!match[2]) return value;
  return match[1] + " · " + label + " " + id + " · " + match[4];
}
