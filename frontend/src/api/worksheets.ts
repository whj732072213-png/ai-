import http from "./http";

export interface Behavior { label: string; expected: string; origin?:Origin }
export interface CollectionRef {requirement_id:number; number:number; snapshot:string}
export interface Design {
  title: string; environment: string; build: string; owner: string;
  preparation: string; cleanup: string; items: Behavior[];
  collection?: CollectionRef;
}
export type ManualStatus = "passed" | "failed" | "review" | "missing";
export type Cleanup = "pending" | "done" | "failed" | "not_needed";
export interface ManualRecord {
  item_id: number | null; status: "passed" | "failed" | "blocked" | "done" | "not_needed";
  actual: string; evidence: string; reviewer: string;
}
export interface Brief extends Pick<Design, "title" | "environment" | "build" | "owner"> {
  id: number; project_id: number; created_at: string; revision: number;
  cleanup_status: Cleanup; summary: Record<ManualStatus | "total", number>;
}
export interface Worksheet extends Brief {
  preparation: string; cleanup: string;
  items: (Behavior & { id: number; status: ManualStatus })[];
  events: (ManualRecord & { created_at: string })[];
  release_authorized: false;
}
const designOptions = {silent:true,timeout:15000};
const root = "/reports/worksheets";
export const listSheets = (project_id: number, page: number) =>
  http.get<never, { items: Brief[]; total: number; page: number; size: number }>(root, { params: { project_id, page, size: 10 } });
export const getSheet = (project_id: number, id: number) =>
  http.get<never, Worksheet>(root + "/" + id, { params: { project_id } });
export const createSheet = (project_id: number, draft: Design) =>
  http.post<never, Worksheet>(root, { project_id, ...draft },designOptions);
export const appendRecord = (sheet: Worksheet, record: ManualRecord) => {
  const {project_id, revision, build, environment} = sheet;
  return http.post<never, Worksheet>(root + "/" + sheet.id + "/events",
    {project_id, revision, build, environment, ...record});
};
export const deleteSheet = ({project_id, id, revision}: Brief) =>
  http.delete<never, {deleted: true; id: number}>(root + "/" + id, { params: { project_id, revision } });

export type DesignKind = "preparation"|"worksheet"|"case";
export interface Origin {kind:DesignKind;id:number;position:number;revision:number;token?:string;edited?:boolean}
export type Selection=Behavior & {origin:Origin;blocked?:string};
export interface CollectionPage {
  items:Selection[]; preparation:string; cleanup:string; excluded:number;
  snapshot:string; total:number; number:number; pages:number; start:number; end:number;
}
export interface DesignResults {
  project_id:number;kind:DesignKind;page:number;more:boolean;hidden:number;
  groups:{id:number;title:string;revision:number;description:string;items:Selection[]}[];
}
export const searchDesigns=(project_id:number,kind:DesignKind,q:string,page:number)=>
  http.post<never,DesignResults>("/reports/designs",{project_id,kind,q,page},designOptions);

export type DesignStep = "clarify" | "review_requirement" | "fix_requirement" | "make_points" |
  "review_point" | "fix_point" | "make_cases" | "review_case" | "fix_case" | "ready";
export interface CoverageCounts {
  covered: number;
  eligible: number;
  uncovered: number;
  pending: number;
}
export interface DesignCheckCounts {
  planned:number; covered:number; uncovered:number;
  exploratory:number; exploratory_reviewed:number;
  unmapped:number; unmatched_cases:number;
}
export interface DesignCheckSource {
  basis:string; line:number|null; case_id:number|null;
}
export interface DesignCheck extends DesignCheckSource {
  title:string; kind:string; outcome:string; question:string; exploratory:boolean;
}
export interface DesignChecks extends DesignCheckCounts {
  rows:DesignCheck[];
  gaps:{line:number|null;quote:string}[];
  unmatched?:DesignCheckSource[];
}
export interface SourceCoverage extends CoverageCounts {
  checks?: DesignChecks | null;
  remaining: {kind: "uncovered" | "pending"; line: number | null; quote: string}[];
  conflicts: string[];
  questions: string[];
  questions_unavailable?: boolean;
}
export interface PointGroupItem {
  id:number; title:string; quote:string; review_revision:string; check_indexes:number[];
}
export interface DesignProgress {
  review_group?:PointGroupItem[];
  group_sizes?:Record<string,number>;
  next_review_point_id?:number;
  project_id: number;
  requirement_id: number;
  requirement_title: string;
  review_status: string;
  points: {total:number; approved:number};
  cases: {total:number; approved:number};
  source_coverage?: SourceCoverage | null;
  step: DesignStep;
  reason: string;
  target_id: number;
  item?: Selection;
  local_drafts: boolean;
  pause?: string;
  bundle?: CollectionPage;
}
export const designProgress = (project_id:number, requirementId:number, point_id?:number, case_id?:number,
  collect=false, batch_no?:number, batch_snapshot?:string) =>
  http.get<never,DesignProgress>("/reports/requirements/"+requirementId+"/design-progress", {
    ...designOptions, params: { project_id, point_id, case_id, collect:collect||undefined, batch_no, batch_snapshot },
  });
export const draftNext = (project_id:number, requirementId:number, point_id?:number) =>
  http.post<never,DesignProgress>("/reports/requirements/"+requirementId+"/draft-next",
    {project_id,point_id},designOptions);
export const draftCases = (project_id:number, requirementId:number, point_ids:number[]) =>
  http.post<never,DesignProgress>("/reports/requirements/"+requirementId+"/draft-cases",
    {project_id,point_ids},{...designOptions,timeout:60000});
