export const stages = [
  ["documents", "文档"], ["requirements", "需求"], ["testpoints", "测试点"], ["testcases", "用例"],
] as const;
export type Stage = (typeof stages)[number][0];

/** Keep the same filters after a review or deletion removes the last row on a page.
 * Each retry strictly decreases the page. Never publish a response for an old scope. */
export async function readReviewPage<T extends { total: number }>(
  page: number, size: number, read: (page: number) => Promise<T>, current: () => boolean,
) {
  while (current()) {
    const result = await read(page);
    if (!current()) return;
    const last = Math.max(1, Math.ceil(result.total / size));
    if (page <= last || !result.total) return { ...result, page: Math.min(page, last) };
    page = last;
  }
}

export interface DesignScope {
  project: number | null;
  document?: number | null;
  requirements?: number[];
  apiDocument?: number;
  points?: number[];
  caseType?: string;
}

/** Only the single-source PRD trail can stand in for its pickers. Keep
 * project-wide lists, special filters, multi-selection and recovery explicit. */
export function canFoldDesignScope(scope: DesignScope, status: string, error: string) {
  return !status && !error && !scope.apiDocument &&
    (scope.project ?? 0) > 0 && (scope.document ?? 0) > 0 &&
    (scope.requirements?.length ?? 0) <= 1 &&
    (scope.caseType === undefined || scope.caseType === "functional");
}

/** Probe only an empty, unreviewed inbox. The second read is a hint, never a
 * replacement list. Keep project, document, type, requirement and point IDs. */
export async function readReviewList<T extends {total:number}>(
  page:number, size:number, filters:Record<string, unknown>,
  read:(params:Record<string, unknown>,options?:{silent:boolean;timeout:number})=>Promise<T>, current:()=>boolean,
) {
  const result=await readReviewPage(page,size,n=>read({...filters,page:n,size}),current);
  if (!result || !current()) return;
  let scopeTotal:number | undefined;
  const { status,review_status,stale,reasoning_type,source,clarification_kind,clarification_status }=filters;
  if (!result.total && (status ?? review_status)==="unreviewed" && stale==null &&
      !reasoning_type && !source && !clarification_kind && !clarification_status) {
    try {
      const all=await read({...filters,status:undefined,review_status:undefined,page:1,size:1,
        include_reviewability:undefined,include_document_queue:undefined}, {silent:true,timeout:3000});
      if (Number.isSafeInteger(all.total) && all.total>=0) scopeTotal=all.total;
    } catch {
      // The inbox is valid. A failed count cannot mean "nothing has been created".
    }
  }
  return current() ? {...result,scopeTotal} : undefined;
}

export interface DocumentQueue {
  project_id: number;
  document_id: number;
  requirements: number;
  cases: number;
  points: number;
  outside_points?: { requirement_id: number; cases: number } | null;
  focus?: { requirement_id: number; unreviewed_points: number; open_questions: number } | null;
  next: {
    id: number;
    title: string;
    step: "review_requirement" | "make_points" | "review_point" | "make_cases" | "review_case";
    count: number;
  } | null;
}

/** A whole-requirement reminder is independent of the selected cases and the export scope. */
export function sourceAttention(scope: DesignScope, data?: DocumentQueue | null) {
  const focus = data?.focus;
  if (!focus || scope.apiDocument || !scope.document || !scope.project || scope.project < 0 ||
      data.project_id !== scope.project || data.document_id !== scope.document || scope.requirements?.length !== 1 ||
      !Number.isSafeInteger(focus.requirement_id) || focus.requirement_id < 1 ||
      focus.requirement_id !== scope.requirements[0]) return;
  const { unreviewed_points: unreviewed, open_questions: open } = focus;
  if (![unreviewed, open].every(n => Number.isSafeInteger(n) && n >= 0) || !(unreviewed + open)) return;
  const label = [unreviewed && `${unreviewed} 个未审测试点`, open && `${open} 条待澄清`].filter(Boolean).join("、");
  const points = designPath("testpoints", { ...scope, points: [] })!;
  points.query.review_status = "unreviewed";
  points.query.stale = "0";
  const questions = designPath("requirements", scope)!;
  questions.query.requirement_id = String(focus.requirement_id);
  questions.query.clarification_status = "open";
  return { label, points: unreviewed ? points : null, questions: open ? questions : null };
}

/** Return a separate navigation target. Never mutate the selected filters or the export payload. */
export function otherPointWork(scope: DesignScope, data?: DocumentQueue | null) {
  const other = data?.outside_points;
  if (!other || scope.apiDocument || !scope.document || !scope.project || scope.project < 0 ||
      data.project_id !== scope.project || data.document_id !== scope.document || !scope.points?.length ||
      !Number.isSafeInteger(other.requirement_id) || other.requirement_id <= 0 ||
      (scope.requirements?.length && !scope.requirements.includes(other.requirement_id)) ||
      !Number.isSafeInteger(other.cases) || other.cases <= 0) return;
  return {count:other.cases, to:designPath("testcases", {
    project:scope.project, document:scope.document, requirements:[other.requirement_id],
  })!};
}

export function documentWork(scope: DesignScope, data?: DocumentQueue | null) {
  const next = data?.next;
  if (!next || scope.apiDocument || !scope.document || !scope.project || scope.project < 0 ||
      data.project_id !== scope.project || data.document_id !== scope.document ||
      !Number.isSafeInteger(next.count) || next.count <= 0 || typeof next.title !== "string" || !next.title.trim() ||
      !Number.isSafeInteger(next.id) || next.id <= 0 || scope.requirements?.includes(next.id)) return;
  const actions = {
    review_requirement: ["requirements", "核对需求"],
    make_points: ["requirements", "还没有测试点"],
    review_point: ["testpoints", `未审测试点 ${next.count} 个`],
    make_cases: ["testpoints", `${next.count} 个已审测试点还没有用例`],
    review_case: ["testcases", `未审用例 ${next.count} 条`],
  } as const;
  if (!Object.prototype.hasOwnProperty.call(actions, next.step)) return;
  const [stage, reason] = actions[next.step];
  const to = designPath(stage, {project:scope.project, document:scope.document, requirements:[next.id]})!;
  if (stage === "requirements") to.query.requirement_id = String(next.id);
  return {to, label:`${next.title} · ${reason}`};
}

// These links are read-only. In particular, document_id on /documents and requirement_id
// on /requirements would open drawers; design_doc and design_req only retain context.
export function designPath(stage: Stage, scope: DesignScope) {
  const { project, document, apiDocument, requirements = [], points = [], caseType } = scope;
  const query: Record<string, string> = { project_id: String(project ?? 0) };
  const reviewing = stage === "testpoints" || stage === "testcases";
  if ((apiDocument || project === -1) && stage === "requirements") return null;
  if (apiDocument) query[reviewing ? "api_document_id" : "design_api"] = String(apiDocument);
  if (document) query[stage === "requirements" ? "document_id" : "design_doc"] = String(document);
  if (requirements.length) {
    const key = reviewing ? (requirements.length === 1 ? "requirement_id" : "requirement_ids") : "design_req";
    query[key] = requirements.join(",");
  }
  if (points.length) {
    // design_point is an action focus for one lineage. Never use it for a list filter.
    const key = stage === "testcases" ? (points.length === 1 ? "test_point_id" : "test_point_ids") : "design_points";
    query[key] = points.join(",");
  }
  // An empty selector on the case list means all types. Undefined is a new flow from a PRD.
  if (stage !== "testcases" && caseType !== undefined && (points.length || document || requirements.length))
    query.design_type = caseType || "all";
  if (document || requirements.length || apiDocument || points.length || project === -1) {
    if (stage !== "documents") query[stage === "testcases" ? "status" : "review_status"] = "all";
    if (stage === "testcases") {
      const type = apiDocument ? "api" : caseType === undefined
        ? (document || requirements.length ? "functional" : "") : caseType || "all";
      if (type) query.case_type = type;
    }
  }
  if (stage === "testcases" && project === -1 && !query.case_type) query.case_type = "api";
  return { path: "/" + stage, query };
}

export function isDesignBatch(scope:DesignScope) {
  return !!scope.points?.length || (scope.requirements?.length ?? 0) > 1;
}

// Never guess a focus from one page of a longer list or from another project.
export function soleApproved<T extends {project_id?:number | null}>(scope:DesignScope,total:number,approved:T[]) {
  if (!scope.project || scope.project < 0 || scope.apiDocument || scope.requirements?.length || scope.points?.length ||
      total!==1 || approved.length!==1 || approved[0].project_id!==scope.project) return;
  return approved[0];
}

// A pasted requirement gets its first document when saved. A batch may span several documents.
export function followScope(scope:DesignScope, record:{projectId:number; documentId?:number; requirementId:number}, whole=false):DesignScope {
  if (!whole && isDesignBatch(scope)) return {...scope,project:record.projectId};
  return {project:record.projectId,document:scope.document ?? record.documentId,
    requirements:[record.requirementId],caseType:whole ? "functional" : scope.caseType};
}

// An origin opens a drawer. It must not replace the point/requirement filters with that single record.
export function originPath(
  kind: "requirement" | "testpoint" | "case", id:number, project:number | null,
  scope?:DesignScope, requirementId?:number | null, pointId?:number | null,
) {
  if (!Number.isSafeInteger(id) || id < 1 || (project !== null && (!Number.isSafeInteger(project) || project < 0))) return null;
  const stage = ({requirement:"requirements",testpoint:"testpoints",case:"testcases"} as const)[kind];
  if (!scope || kind === "case" || !(scope.document || scope.apiDocument || scope.requirements?.length || scope.points?.length)) {
    return {path:"/"+stage,query:{project_id:String(project ?? 0), [kind+"_id"]:String(id)}};
  }
  const req = kind === "requirement" ? id : requirementId;
  const point = kind === "testpoint" ? id : pointId;
  if ((scope.project && scope.project !== (project ?? -1)) ||
      (req && scope.requirements?.length && !scope.requirements.includes(req)) ||
      (point && scope.points?.length && !scope.points.includes(point))) return null;
  const requirements = scope.requirements?.length || scope.points?.length ? scope.requirements : req ? [req] : [];
  const target = designPath(stage,{...scope,project:project ?? scope.project,requirements});
  if (!target) return null;
  target.query[kind+"_id"] = String(id);
  if (kind === "requirement" && point && scope.points?.includes(point)) target.query.design_point = String(point);
  return target;
}

export function scopedIds(raw: unknown): number[] | null {
  if (raw === undefined) return [];
  if (typeof raw !== "string") return null;
  const values = raw.split(",");
  if (values.length > 200 || values.some(v => !/^\d+$/.test(v) || Number(v) <= 0 || !Number.isSafeInteger(Number(v)))) return null;
  return [...new Set(values.map(Number))];
}

export function retainedCaseType(raw: unknown) {
  return raw === "functional" || raw === "api" || raw === "all" ? raw : undefined;
}

/** Do not coerce a repeated, malformed or rounded ID into a different review scope. */
export function invalidDesignQuery(query: Record<string, unknown>) {
  const project = query.project_id;
  if (project !== undefined && project !== "-1" && project !== "0" && project !== "all"
      && (typeof project !== "string" || !/^\d+$/.test(project) || Number(project) < 1
        || !Number.isSafeInteger(Number(project)))) return true;
  if (query.design_doc !== undefined && query.design_api !== undefined) return true;
  for (const key of ["design_doc","design_api"]) {
    const raw = query[key];
    if (raw !== undefined && (typeof raw !== "string" || raw.includes(",") || !scopedIds(raw))) return true;
  }
  return !scopedIds(query.design_req) || !scopedIds(query.design_points)
    || (query.design_type !== undefined && !retainedCaseType(query.design_type))
    || (query.case_type !== undefined && !retainedCaseType(query.case_type));
}

interface ReviewRow {
  id: number;
  project_id?: number | null;
  requirement_id?: number | null;
  status?: string;
  review_status?: string;
  stale?: boolean;
  approval_blocker?: string;
  has_unresolved_conflict?: boolean;
}

type LinkedRow = ReviewRow & {
  test_point_id?: number;
  case_type?: string;
  source?: string;
  api_spec_id?: number | null;
  api_document_id?: number | null;
  requirement_document_id?: number | null;
  approval_requirement_document_id?: number | null;
  newer_document?: {document_id:number;previous:number;current:number};
};

/** 只读提示。重开时仍按服务端当前的项目、文档和版本取原文。 */
export function documentUpgrade(scope:DesignScope,rows:LinkedRow[]){
  const {project,document,requirements}=scope, version=rows[0]?.newer_document;
  if(!version || !project || !document || scope.apiDocument || requirements?.length!==1 ||
      ![project,document,requirements[0],version.current,version.previous].every(id=>Number.isSafeInteger(id)&&id>0) ||
      version.current<=version.previous || version.document_id!==document)return;
  if(rows.some(row=>row.stale || row.api_spec_id || row.api_document_id || !row.approval_blocker ||
    row.project_id!==project || row.requirement_id!==requirements[0] ||
    (row.requirement_document_id && row.requirement_document_id!==document) ||
    row.newer_document?.document_id!==document || row.newer_document.previous!==version.previous ||
    row.newer_document.current!==version.current))return;
  return {project,document,previous:version.previous,version:version.current,local:true};
}

export function sourceCasePages(scope:DesignScope, id:number|null, status:string, stale:number|null):boolean {
  return !!(scope.project && scope.project>0 && scope.document && scope.document>0 && !scope.apiDocument &&
    id && id>0 && scope.requirements?.length===1 && scope.requirements[0]===id && !scope.points?.length &&
    scope.caseType==="functional" && !status && stale===null);
}

/** The status sort in the three list APIs ranks every unreviewed row before
 * approved/rejected rows. This shortcut never applies to chronological lists. */
export function hasLaterReviews(rows: ReviewRow[], page:number, size:number, total:number, byStatus = true) {
  if (page * size >= total) return false;
  return !byStatus || !rows.some(row => ["approved","rejected"].includes(row.review_status ?? row.status ?? ""));
}

/** A decision can move the active requirement past page one. Fetch only that
 * record with the same list filters. Never insert it into the visible page. */
export async function offPageRequirement<T extends ReviewRow & { document_id:number }>(
  scope: DesignScope, page: {items:T[];total:number}, read:(id:number)=>Promise<{items:T[]}>,
): Promise<T | undefined> {
  if (!scope.project || scope.project < 0 || !scope.document || scope.apiDocument ||
      scope.requirements?.length !== 1 || page.total <= page.items.length) return;
  const id = scope.requirements[0];
  if (!Number.isSafeInteger(id) || id < 1 || page.items.some(row => row.id === id)) return;
  const data = await read(id);
  return data.items.find(row => row.id === id && row.project_id === scope.project && row.document_id === scope.document);
}

export function inDesignScope(row: LinkedRow, scope: DesignScope) {
  const { project, apiDocument, document, requirements = [], points = [] } = scope;
  const point = "test_point_id" in row ? row.test_point_id : row.id;
  return (!project || (row.project_id ?? -1) === project)
    && (!scope.caseType || scope.caseType === "all" || !("test_point_id" in row) || scope.caseType === row.case_type)
    && (!apiDocument || row.api_document_id === apiDocument)
    && (!document || row.requirement_document_id === document)
    && (!requirements.length || requirements.includes(row.requirement_id ?? 0))
    && (!points.length || points.includes(point ?? 0));
}

export function reviewQueue<T extends ReviewRow>(rows: T[]) {
  const ready: T[] = [], paused: T[] = [], approved: T[] = [];
  for (const row of rows) {
    const status = row.review_status ?? row.status ?? "";
    if (status === "rejected") continue;
    if (row.stale || row.approval_blocker || row.has_unresolved_conflict) paused.push(row);
    else if (status === "approved") approved.push(row);
    else if (["needs_review", "draft", "generated"].includes(status)) ready.push(row);
  }
  return { ready, paused, approved };
}

export function afterDecision<T extends ReviewRow>(ready: T[], current: ReviewRow) {
  const others = ready.filter(row => row.id !== current.id);
  return others.find(row => current.requirement_id && row.requirement_id === current.requirement_id) ?? others[0];
}

// Only for a scoped design handoff. Keep the server's order inside each part of this page.
export function reviewFirst<T extends ReviewRow>(rows: T[]): T[] {
  const { ready } = reviewQueue(rows);
  const focus = new Set(ready.map(row => row.id));
  return [...ready, ...rows.filter(row => !focus.has(row.id))];
}

const validId = (id?: number | null): id is number => Number.isSafeInteger(id) && (id ?? 0) > 0;

/** A page is one read-only hint, never a new filter. The largest point page has 100 rows. */
export function reviewSourceIds(scope: DesignScope, rows: LinkedRow[]) {
  const { project, document, requirements = [], points = [] } = scope;
  if (!validId(project) || (document != null && !validId(document)) || scope.apiDocument ||
      scope.caseType === "api" || requirements.length > 1 || (!requirements.length && points.length) ||
      !rows.length || rows.length > 100) return [];
  const ids = new Set<number>();
  for (const row of rows) {
    const id = row.requirement_id;
    if (!validId(id) || row.project_id !== project || (requirements.length && requirements[0] !== id) ||
        (points.length && !points.includes(row.test_point_id ?? row.id)) ||
        !row.approval_blocker?.trim() || row.stale || row.has_unresolved_conflict ||
        row.api_document_id != null || row.api_spec_id != null ||
        (row.case_type !== undefined && row.case_type !== "functional") ||
        (row.source !== undefined && !["requirement","llm"].includes(row.source))) return [];
    for (const state of [row.status, row.review_status]) {
      if (state !== undefined && !["needs_review","draft","generated"].includes(state)) return [];
    }
    // Old list responses omit the field. An explicit null means another blocker.
    for (const doc of [row.requirement_document_id, row.approval_requirement_document_id]) {
      if (doc !== undefined && (!validId(doc) || (document && doc !== document))) return [];
    }
    ids.add(id);
  }
  return [...ids];
}

// The requirement list supplies the real document. Never infer a target from a reason string.
export function pendingSourcePath(
  scope: DesignScope, queue: ReturnType<typeof reviewQueue<LinkedRow>>,
  sources: (ReviewRow & { document_id: number })[],
) {
  if (queue.ready.length || queue.approved.length) return;
  const ids = new Set(reviewSourceIds(scope, queue.paused));
  if (!ids.size) return;
  const documents = new Map<number,number>();
  for (const req of sources) {
    if (!ids.has(req.id)) continue;
    if (documents.has(req.id) || req.project_id !== scope.project || req.review_status !== "needs_review" ||
        req.stale || req.has_unresolved_conflict || !validId(req.document_id) ||
        (scope.document && scope.document !== req.document_id)) return;
    documents.set(req.id,req.document_id);
  }
  if (documents.size !== ids.size) return;
  for (const row of queue.paused) {
    const doc = documents.get(row.requirement_id!);
    if ((row.requirement_document_id && row.requirement_document_id !== doc) ||
        (row.approval_requirement_document_id && row.approval_requirement_document_id !== doc)) return;
  }
  const id = queue.paused[0].requirement_id!;
  const target = designPath("requirements", { ...scope, requirements:[id], document:documents.get(id) })!;
  return { path: target.path, query: { ...target.query, requirement_id: String(id) } };
}

/** 只读跳转。项目列表只检查当前页，不推断后续页，也不按阻断文案猜测来源。 */
export function pageReviewSource(
  scope: DesignScope,
  rows: LinkedRow[],
  sources: (ReviewRow & { document_id:number; title?:string })[],
) {
  const queue = reviewQueue(rows);
  if (queue.paused.length !== rows.length || rows.some(row => !row.status && !row.review_status)) return;
  const to = pendingSourcePath(scope,queue,sources);
  if (!to) return;
  if (scope.requirements?.length) {
    return { to, label:"核对来源需求", advice:"来源需求待复核，先核对原文和业务规则" };
  }
  const source = sources.find(row => row.id === rows[0].requirement_id);
  const chars = Array.from(source?.title?.trim().replace(/\s+/g," ") || "");
  const title = chars.slice(0,24).join("") + (chars.length > 24 ? "…" : "");
  const advice = title ? `本页的来源需求都待复核，从「${title}」开始` : "本页的来源需求都待复核，先看第一条的原文和规则";
  return { to, label:"核对需求 "+to.query.requirement_id, advice };
}

// A point filter or multi-requirement batch belongs to the user. Only a guided
// single-requirement draft can suggest a sibling, after an explicit decision.
export function nextLocalReview(
  scope:DesignScope,
  focus:{projectId:number;requirementId:number;pointId?:number;caseId?:number},
  state:import("@/api/worksheets").DesignProgress,
) {
  if (!state.local_drafts || state.pause || !focus.pointId || focus.caseId || scope.apiDocument ||
      !["review_case","ready"].includes(state.step) || state.project_id!==focus.projectId ||
      state.requirement_id!==focus.requirementId || scope.project!==focus.projectId ||
      scope.requirements?.length!==1 || scope.requirements[0]!==focus.requirementId ||
      scope.points?.length || (scope.caseType && scope.caseType!=="functional") ||
      state.points.total<=1 || state.points.approved<1) return;
  const next=state.next_review_point_id;
  if (next!==undefined) {
    if (Number.isSafeInteger(next) && next>0 && next!==focus.pointId && state.points.approved<state.points.total)
      return {point:next};
    return;
  }
  if (state.points.total===state.points.approved && state.cases.total>0) return {cases:true};
}

/** 同一版本的模块只用于切换。进入某个模块时始终只传单一需求，保留手选批次原有语义。 */
export function moduleLinks(scope:DesignScope, rows:import("@/api/requirements").Requirement[]) {
  if (!scope.project || scope.project<1 || !scope.document || scope.apiDocument || scope.points?.length ||
      scope.requirements?.length!==1 || (scope.caseType && scope.caseType!=="functional")) return [];
  const id=scope.requirements[0];
  const current=rows.find(r=>r.id===id);
  if (!current?.document_version_id) return [];
  const records=rows.filter(r=>r.project_id===scope.project && r.document_id===scope.document &&
    r.document_version_id===current.document_version_id && !r.stale && r.preparation_mode==="new" &&
    Number.isSafeInteger(r.preparation_line) && r.preparation_line!>0);
  if(records.length<2 || !records.includes(current) || new Set(records.map(r=>r.id)).size!==records.length ||
     new Set(records.map(r=>r.preparation_line)).size!==records.length)return [];
  return records.sort((a,b)=>a.preparation_line!-b.preparation_line!).map(item=>({
    item, current:item.id===id, to:{path:"/requirements",query:{
      requirement_id:String(item.id),project_id:String(item.project_id),document_id:String(item.document_id),
      design_req:String(item.id),review_status:"all",design_for:String(item.id),
    }},
  }));
}

export function reviewGroup(state:import("@/api/worksheets").DesignProgress, project:number, requirement:number, point:number) {
  const group=state.review_group, coverage=state.source_coverage, checks=coverage?.checks;
  if (!state.local_drafts || state.pause || state.project_id!==project || state.requirement_id!==requirement ||
      state.target_id!==point || state.step!=="review_point" || state.review_status!=="approved" ||
      state.cases.total!==0 || state.points.approved!==0 || !group || group.length<2 || group.length>50 ||
      group.length!==state.points.total || !coverage || coverage.eligible!==group.length || coverage.conflicts.length ||
      !checks || checks.unmapped || checks.rows.length!==checks.planned+checks.exploratory) return;
  const indexes=new Set<number>(), ids=new Set<number>();
  const items=[];
  for (const p of group) {
    if (ids.has(p.id) || !Number.isSafeInteger(p.id) || p.id<=0 || !p.review_revision || !p.quote ||
        !p.title || !Array.isArray(p.check_indexes) || !p.check_indexes.length)return;
    const rows=[];
    for(const index of p.check_indexes){
      const row=checks.rows[index];
      if(indexes.has(index) || !Number.isSafeInteger(index) || !row?.basis || !p.quote.includes(row.basis) ||
        !row.title || (row.exploratory ? !row.question || row.outcome : !row.outcome))return;
      rows.push(row);
      indexes.add(index);
    }
    if(!rows.some(row=>!!row.outcome))return;
    ids.add(p.id);
    // 只合并同一个测试点、同一行原文、每一项都附带的相同追问。用例数据保留原样。
    const first=rows[0];
    const sharedQuestion=rows.length>1 && first.question && rows.every(r=>
      !r.exploratory && !!r.outcome && r.basis===first.basis && r.line===first.line &&
      r.question===first.question) ? first.question : "";
    items.push({...p,checks:rows,sharedQuestion});
  }
  if(!ids.has(point) || indexes.size!==checks.rows.length)return;
  const attached=items.reduce((n,item)=>n+(item.sharedQuestion ? 1 :
    item.checks.filter(r=>!r.exploratory && r.outcome && r.question).length),0);
  return {items,ids:[...ids],planned:checks.planned,explore:checks.exploratory,pending:coverage.pending,attached};
}

export function exactGroup(response:import("@/api/testcases").BulkReviewResult, ids:number[], dry:boolean) {
  const actual=response.ids;
  return ids.length>1 && new Set(ids).size===ids.length && response.dry_run===dry && (!dry || !!response.preview_token) &&
    response.skipped===0 && !response.skipped_semantic && !response.stale && response.affected===ids.length &&
    Array.isArray(actual) && actual.length===ids.length && new Set(actual).size===ids.length && actual.every(id=>ids.includes(id));
}

export function awaitingAnswer(row:import("@/api/testcases").TestCase) {
  const item=row.local_check;
  return !!item?.exploratory && !item.outcome && !!item.question && row.review_reason==="quality_issues" &&
    row.quality_issues?.length===2 && row.quality_issues.includes("用例存在待确认内容，需人工复核") &&
    row.quality_issues.includes(item.question);
}

export function canPickOutcome(row:import("@/api/testcases").TestCase) {
  const item=row.local_check;
  return !!item && item.exploratory===false && !!item.outcome?.trim() && row.case_type==="functional" &&
    !!row.project_id && !!row.requirement_id && !!row.review_revision && !row.locked && row.manual_edited===false &&
    row.reasoning_type==="explicit" && row.quality_issues?.length===0 && reviewQueue([row]).ready.length===1 &&
    row.steps?.filter(step=>typeof step==="string" && step.startsWith("本项判定　")).length===1 &&
    row.steps.includes("本项判定　"+item.outcome);
}
