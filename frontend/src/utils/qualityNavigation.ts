import { categoryLabel } from './labels';
import type { QualityIssue } from '@/api/quality';

type Reference = Pick<QualityIssue, 'object_type' | 'object_id' | 'object_project_id'>;

function validId(id: unknown): id is number {
  return Number.isSafeInteger(id) && (id as number) > 0;
}

/** Use the report and the recorded project, never a title search or the latest filter. */
export function qualityIssueLocation(
  issue: Reference,
  reportProjectId: number | null,
): { path: string; query: Record<string, string> } | null {
  const project = issue.object_project_id;
  if (!validId(issue.object_id)) return null;
  if (!(reportProjectId === null || reportProjectId === 0 || validId(reportProjectId))) return null;
  if (project != null && !validId(project)) return null;
  if (reportProjectId && project !== undefined && project !== reportProjectId) return null;
  const destinations: Record<string, [string, string]> = {
    requirement: ['/requirements', 'requirement_id'],
    test_point: ['/testpoints', 'testpoint_id'],
    test_case: ['/testcases', 'case_id'],
  };
  if (!Object.prototype.hasOwnProperty.call(destinations, issue.object_type)) return null;
  const [path, field] = destinations[issue.object_type];
  return {
    path, query: { project_id: String(project ?? reportProjectId ?? 0), [field]: String(issue.object_id) },
  };
}

const kinds: Record<string, string> = { requirement: '需求', test_point: '测试点', test_case: '用例' };

export function qualityIssueType(type: string): string {
  return Object.prototype.hasOwnProperty.call(kinds, type) ? kinds[type] : '对象';
}

export function qualityIssueTitle(issue: QualityIssue): string {
  return issue.object_title?.trim()
    || (issue.object_type === 'requirement' && issue.requirement_id === issue.object_id ? issue.requirement_title?.trim() : '')
    || '';
}

export function qualityMessage(text: string) {
  const dimensions = /^测试维度提示：缺少 ([a-z_, ]+) 类测试点（仅供参考，不判定缺陷）$/.exec(text);
  if (dimensions) {
    const names = dimensions[1].split(',').map(key => categoryLabel(key.trim()));
    return '建议核对是否需要以下测试点 · ' + names.join('、');
  }
  return text.replace(/(需求|测试点|用例)\s*#(\d+)/g, '$1编号 $2');
}

/** A number is an exact lookup. Text searches both names and the original diagnostic. */
export function qualityIssueMatches(item: QualityIssue, keyword: string): boolean {
  const text = keyword.trim().toLowerCase();
  if (!text) return true;
  const lookup = /^(需求|测试点|用例)?\s*(?:编号|#|＃)?\s*(\d+)$/.exec(text);
  if (lookup) {
    const [, kind, value] = lookup;
    const match = (id: unknown) => validId(id) && String(id) === value;
    if ((!kind || kind === qualityIssueType(item.object_type)) && match(item.object_id)) return true;
    if ((!kind || kind === '需求') && match(item.requirement_id)) return true;
    return (!kind || kind === '测试点') && match(item.test_point_id);
  }
  return [qualityIssueTitle(item), item.requirement_title, item.code, item.message, qualityMessage(item.message)]
    .some(value => value?.toLowerCase().includes(text));
}
