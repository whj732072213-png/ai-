import type { Clarification, Requirement } from "@/api/requirements";
import type { TestCaseDetail } from "@/api/testcases";
import type { SourceCoverage } from "@/api/worksheets";

export function pendingCaseQuestion(item?: TestCaseDetail | null): string {
  if (!item || item.case_type !== "functional" || item.status !== "needs_review" || item.stale) return "";
  if (item.review_question?.trim()) return item.review_question.trim();
  // 本机联动同时将问题写进测试数据和质量提示。单凭数据字段名不能判定业务待确认。
  const question = item.test_data?.["待确认"];
  return item.reasoning_type === "unknown" && typeof question === "string" && item.quality_issues?.includes(question)
    ? question.trim() : "";
}

export function sourceNotice(coverage?:SourceCoverage | null) {
  if (!coverage?.pending) return "";
  const kind = coverage.conflicts.length ? "原文存在冲突，" : "";
  return kind + "还有 " + coverage.pending + " 处待核对，这些内容不会用于本机起草。";
}

/** Keep formal decisions, preparation notes and analysis suggestions in their own units. */
export function reviewQuestions(requirement: Requirement, clarifications: Clarification[]) {
  const open = clarifications.filter(row => row.status === "open");
  const tasks = [...open, ...clarifications.filter(row => row.status !== "open")];
  const sheet = requirement.preparation_questions;
  const items = sheet?.state === "current" ? sheet.items : [];
  const unanswered = items.filter(item => !item.answer.trim());
  const notes = requirement.analysis_notes || [];
  const history = sheet?.state === "historical" ? "准备单仅供回看"
    : sheet?.state === "unavailable" ? "准备单原文无法核实" : "";
  const summary = [
    tasks.length && (open.length ? `待澄清 ${open.length} 条` : `已处理 ${tasks.length} 条澄清`),
    items.length && `准备单 ${items.length} 问` + (unanswered.length ? `，${unanswered.length} 条未填答复` : "，已填答复"),
    history, notes.length && `分析附注 ${notes.length} 条`,
  ].filter(Boolean).join(" · ");
  const attention = [
    open.length && `还有 ${open.length} 条正式澄清待处理`,
    unanswered.length && `准备单有 ${unanswered.length} 条未填答复`,
    history,
  ].filter(Boolean).join("，");
  return {
    tasks, items, notes, history, summary,
    preview: open[0]?.question || unanswered[0]?.question || items[0]?.question || notes[0] || "",
    notice: attention ? attention + "。通过需求不会处理这些问题。" : "",
    editable: sheet?.state === "current" && sheet.editable,
    hasSheet: !!requirement.preparation_mode && sheet?.state !== "unavailable",
  };
}
