import { ref, watch, type Ref } from "vue";

type RecordRef = { id: number; review_revision?: string };

export function isReviewConflict(error: unknown) {
  return (error as { response?: { status?: number } } | null)?.response?.status === 409;
}

// Show the fields to re-read. Do not echo old text, API parameters or assertion values.
function describeChange(previous: RecordRef, latest: RecordRef) {
  const before = previous as Record<string, unknown>;
  const after = latest as Record<string, unknown>;
  const labels: Record<string, string> = {
    title:"标题", name:"标题", description:"描述", module_name:"模块", priority:"优先级", level:"优先级",
    preconditions:"前置条件", postconditions:"后置条件", expected_behavior:"预期行为",
    steps:"步骤", test_data:"测试数据", expected_result:"预期结果", request:"请求", assertions:"断言",
    status:"审核状态", review_status:"审核状态", stale:"有效性", locked:"锁定状态",
    rule_refs:"关联规则", review_reason:"复核原因", approval_blocker:"复核条件",
  };
  const fields = Object.keys(labels).filter(key => JSON.stringify(before[key]) !== JSON.stringify(after[key]));
  const version = Number.isSafeInteger(after.version) && before.version !== after.version ? " v" + after.version : "";
  const focus = fields.length ? "请重新核对" + fields.map(key => labels[key]).join("、") : "请重新核对来源、依据和状态";
  return "本次复核未提交。已重新读取编号 " + latest.id + version + "。" + focus + "。";
}

/** Only repeat reads. An old decision cannot move to another record or retry a write. */
export function useReviewRecovery<T extends RecordRef>(options: {
  current: () => RecordRef | null | undefined;
  editing: () => boolean;
  rows: () => T[];
  selection: Ref<T[]>;
  reload: (id:number) => Promise<unknown>;
  refresh: () => Promise<unknown>;
}) {
  const reviewNotice = ref("");
  const batchNotice = ref("");
  watch(options.current, () => { reviewNotice.value = ""; }, { flush:"sync" });
  watch([options.rows, options.selection], () => { batchNotice.value = ""; }, { flush:"sync" });

  async function recoverReview(error: unknown, previous: RecordRef) {
    if (!isReviewConflict(error)) return;
    if (options.current() !== previous) return;
    if (options.editing()) {
      reviewNotice.value = "本次复核未提交。已保留编辑内容，请先核对最新版。";
      return;
    }
    const [latest] = await Promise.all([
      options.reload(previous.id).then(() => options.current()), options.refresh(),
    ]);
    if (latest?.id === previous.id && options.current() === latest) {
      reviewNotice.value = describeChange(previous, latest);
    }
  }

  async function recoverBatch(error: unknown, requested: T[]) {
    if (!isReviewConflict(error) || options.selection.value !== requested) return;
    options.selection.value = [];
    await options.refresh();
    if (!options.selection.value.length && options.rows().length) {
      batchNotice.value = "这批记录有变化，本次复核未提交。请核对最新内容，重新勾选。";
    }
  }
  return { reviewNotice, batchNotice, recoverReview, recoverBatch };
}
