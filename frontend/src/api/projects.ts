import http from "./http";

/**
 * 项目响应契约（A2 第一组）：字段与后端 OpenAPI `components.schemas.ProjectBrief` 对齐。
 *
 * 约定：
 * - 核心字段与当前基线统计字段全部必填；可空字段须显式 `T | null`（当前项目字段均非空）。
 * - 统计字段来自 `project_assets.register_count_provider` 动态注册；后端新增模块统计字段
 *   属于兼容性新增，前端按实际依赖声明，不要求立即声明未来字段。
 * - `created_at` / `updated_at` 为后端 UTC 无时区 ISO 字符串。
 * - 跨端检查见 `scripts/check-project-contract.mjs`（已接入 `npm run build`）。
 */
export interface Project {
  id: number;
  name: string;
  description: string;
  system_url: string;
  status: string;
  /** 内置项目（自动化测试平台自身）：不可归档/改名，智能发现只对它开放 */
  is_builtin: boolean;
  /** 创建时间（UTC 无时区 ISO 字符串） */
  created_at: string;
  /** 更新时间（UTC 无时区 ISO 字符串） */
  updated_at: string;
  documents: number;
  requirements: number;
  testpoints: number;
  testcases: number;
  /** 0031（INF3）：接口环境/执行按项目统计口径 */
  environments: number;
  executions: number;
  e2e_environments: number;
  e2e_scenarios: number;
  e2e_suites: number;
  e2e_runs: number;
}

export interface ProjectPage {
  items: Project[];
  total: number;
  page: number;
  size: number;
}

/**
 * 归档影响面计数（`project_assets.register_archive_hook` 动态聚合）。
 * 当前基线归档键全部必填；未来模块归档钩子新增键由后端兼容保留，前端按实际依赖声明。
 */
export interface ProjectArchiveAffected {
  documents: number;
  requirements: number;
  testpoints: number;
  testcases: number;
  environments: number;
  e2e_environments: number;
  e2e_scenarios: number;
  e2e_suites: number;
}

/** `DELETE /api/projects/{id}`（未确认）：预览，不写库。 */
export interface ProjectArchivePreview {
  deleted: false;
  requires_confirm: true;
  affected: ProjectArchiveAffected;
}

/** `DELETE /api/projects/{id}?confirm=true`：确认归档已执行。 */
export interface ProjectArchiveConfirmed {
  deleted: true;
  affected: ProjectArchiveAffected;
}

export type ProjectArchiveResponse = ProjectArchivePreview | ProjectArchiveConfirmed;

export function listProjects(params?: Record<string, unknown>, config: {silent?: boolean} = {}): Promise<ProjectPage> {
  return http.get("/projects", { ...config, params }) as unknown as Promise<ProjectPage>;
}

export function getProject(id: number, config: Record<string, unknown> = {}) {
  return http.get(`/projects/${id}`, { ...config }) as unknown as Promise<Project>;
}

export function createProject(data: Record<string, unknown>, config: Record<string, unknown> = {}) {
  return http.post("/projects", data, { ...config }) as unknown as Promise<Project>;
}

export function updateProject(id: number, data: Record<string, unknown>, config: Record<string, unknown> = {}) {
  return http.patch(`/projects/${id}`, data, { ...config }) as unknown as Promise<Project>;
}

export function deleteProject(id: number, confirm = false): Promise<ProjectArchiveResponse> {
  return http.delete(`/projects/${id}`, { params: { confirm } }) as unknown as Promise<ProjectArchiveResponse>;
}

export function getProjectStats(id: number) {
  return http.get(`/projects/${id}/stats`) as unknown as Promise<Record<string, number>>;
}
