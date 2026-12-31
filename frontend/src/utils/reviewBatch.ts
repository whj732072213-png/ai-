import { h } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import type { BulkReviewResult } from "@/api/testcases";

type Choice = { id: number; title?: string; name?: string; review_revision?: string;
  local_check?: {outcome:string;question:string;exploratory:boolean};
  steps?:string[]; preconditions?:string[] };
type Review = (body: Record<string, unknown>) => Promise<BulkReviewResult>;

// An old/partial response must never turn a guarded decision into an unconditional one.
export function revisionOf(row: { review_revision?: string } | undefined | null) {
  if (row?.review_revision) return row.review_revision;
  ElMessage.warning("没有读到当前版本，请刷新页面后重新核对。");
  return null;
}

// Classify skipped rows using the backend counts. The two reasons are disjoint.
// A missing/deleted ID is absent from both affected and skipped.
function excluded(result: BulkReviewResult, asked: number) {
  const semantic = result.skipped_semantic ?? 0;
  const stale = result.stale ?? Math.max(0, (result.skipped ?? 0) - semantic);
  const other = asked - (result.affected ?? 0) - semantic - stale;
  return [
    semantic > 0 && "待核对来源或预期 " + semantic + " 条",
    stale > 0 && "已失效 " + stale + " 条",
    other > 0 && "不可用或状态已变化 " + other + " 条",
  ].filter(Boolean).join("，");
}

export async function reviewBatch(rows: Choice[], action: "approve" | "reject", review: Review) {
  if (!rows.length) return false;
  const titles = new Map(rows.map(row => [row.id, row.title || row.name || "未命名"]));
  const requested = [...titles.keys()];
  const input = { action, reviewer: "ui", reason: action };
  const expected_revisions: Record<number, string> = {};
  for (const row of rows) {
    const version = revisionOf(row);
    if (!version) return false;
    expected_revisions[row.id] = version;
  }
  const preview = await review({ ...input, ids: requested, expected_revisions, dry_run: true });
  const ids = preview.ids;
  if (preview.dry_run !== true || !preview.preview_token || !Array.isArray(ids) || ids.length !== preview.affected ||
      new Set(ids).size !== ids.length || ids.some(id => !titles.has(id) || !Number.isSafeInteger(id) || id <= 0)) {
    ElMessage.warning("无法核实预演范围，请刷新后重新选择。");
    return false;
  }
  const label = action === "approve" ? "通过" : "驳回";
  const skipped = excluded(preview, requested.length);
  const line = (value: string) => h("p", { style: { margin: "6px 0" } }, value);
  if (!ids.length) {
    await ElMessageBox.alert(h("div", [
      line(skipped),
      line(preview.skipped_semantic ? "请打开详情，核对来源和预期后再复核。" : "请先查看有效状态，再选择本次的处理范围。"),
    ]), "暂无可" + label + "的条目", { type: "warning", confirmButtonText: "知道了" });
    return false;
  }
  const summary = "本次" + label + " " + ids.length + " 条" + (skipped ? "，跳过 " + (requested.length - ids.length) + " 条" : "");
  const included=new Map(rows.filter(r=>ids.includes(r.id)).map(r=>[r.id,r]));
  const open=[...included.values()].filter(r=>r.local_check?.exploratory).length;
  const partial=[...included.values()].filter(r=>r.local_check?.outcome && r.local_check.question).length;
  const scope = h("ol", { style: {
    maxHeight: "28vh", overflowY: "auto", overflowWrap: "anywhere",
    paddingLeft: "22px", margin: "8px 0", fontSize: "13px",
  } }, ids.map(id => {
    const row=included.get(id),hint=row?.local_check;
    const title=titles.get(id)+" · 编号 "+id;
    if(!hint)return h("li",title);
    return h("li",{style:{marginBottom:"10px"}},[
      h("strong",title),hint.outcome && h("div","判定 · "+hint.outcome),
      hint.question && h("div",{style:{color:"var(--app-warning-text)"}},"待确认 · "+hint.question),
      h("details",[h("summary",{style:{cursor:"pointer",color:"var(--app-brand)"}},"查看准备与操作"),
        ...[...row.preconditions||[],...row.steps||[]].filter(s=>!s.startsWith("本项判定　")&&!s.startsWith("待确认　"))
          .map(step=>h("div",step))]),
    ]);
  }));
  await ElMessageBox.confirm(h("div", [
    h("strong", summary), skipped && line(skipped),
    preview.needs_review ? line("所选含 " + preview.needs_review + " 条「待复核」") : null,
    open && action==="approve" ? line("包含 "+open+" 条待确认探索，没有明确判定。可取消，单独核对这些条目。") : null,
    partial && action==="approve" ? line("其中 "+partial+" 条用例附带追问，请只按已明确的部分核对。") : null, scope,
    line(action === "approve" ? "通过后会锁定上列条目，重新生成不会覆盖。请确认已逐条核对。" : "仅驳回上列条目，重新生成不会覆盖。"),
  ]), "批量复核确认", { type: "warning", confirmButtonText: "确认" + label, cancelButtonText: "取消" });
  // Never widen the approved scope, even if another tab resolves a blocker after preview.
  const result = await review({ ...input, ids, preview_token: preview.preview_token });
  const affected = result.affected ?? 0;
  const parts = ["已" + label + " " + affected + " 条"];
  if (skipped) parts.push("预演已排除 " + (requested.length - ids.length) + " 条");
  if (affected < ids.length) parts.push("提交时另有 " + excluded(result, ids.length));
  return { message: parts.join("，"), partial: affected < requested.length };
}

// 后端提交与重新读取列表是两件事。延迟时保持载入中，断网时只引导重新读，避免重复提交。
export function reportBatch(result: {message:string;partial:boolean}, refreshFailed:boolean) {
  if (refreshFailed) ElMessage.warning(result.message+"。列表尚未更新，请重试加载，无需重复提交。");
  else if (result.partial) ElMessage.warning(result.message);
  else ElMessage.success(result.message);
}


type DeletionResult = {
  deleted?: boolean;
  requires_confirm?: boolean;
  affected?: Record<string, number>;
  blockers?: unknown[];
  preview_token?: string;
};

// A changing chain cannot be confirmed from a stale count. Only this preview can authorize the next request.
export async function confirmDesignDeletion(
  request: (token?: string) => Promise<DeletionResult>,
  describe: (affected: Record<string, number>) => string,
  bulk = false,
) {
  try {
    const preview = await request();
    if (preview.blockers?.length) {
      ElMessage.warning("关联的浏览器场景已被套件引用。请先从套件移除，再核对删除范围。");
      return false;
    }
    if (!preview.requires_confirm || !preview.affected || !preview.preview_token) {
      ElMessage.warning("未能核实删除范围，请刷新后重新选择。");
      return false;
    }
    const scenarios = preview.affected.scenarios ?? preview.affected.scenarios_removed ?? 0;
    const extra = scenarios ? "，以及关联的浏览器场景 " + scenarios + " 条" : "";
    await ElMessageBox.confirm(
      describe(preview.affected) + extra + "。含已复核资产，整链软删除。确认删除？",
      bulk ? "批量删除确认" : "删除确认",
      {type: "warning", confirmButtonText: "删除", cancelButtonText: "取消"},
    );
    const result = await request(preview.preview_token);
    if (!result.deleted) {
      ElMessage.warning("未能确认删除结果，请刷新后核对。");
      return false;
    }
    ElMessage.success("已删除");
    return true;
  } catch {
    // Cancel leaves the chain intact. HTTP errors are shown by the global interceptor.
    return false;
  }
}
