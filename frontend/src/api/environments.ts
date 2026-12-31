import http from "./http";

export interface Environment {
  id: number;
  name: string;
  base_url: string;
  allow_writes?: boolean;
  allow_hosts: string[];
  timeout: number;
  max_response_bytes: number;
  /** 0031：所属项目（NULL=未归属）与项目名/状态（展示用） */
  project_id?: number | null;
  project_name?: string;
  project_status?: string;
}

export interface EnvironmentRow extends Environment {
  project_id: number | null;
  project_name: string;
  project_status: string;
  allow_writes: boolean;
  revision: string;
}

export function pageEnvironments(params: Record<string, unknown>, config?: Record<string, unknown>) {
  return http.get("/environments/page", { ...config, params }) as unknown as Promise<{
    items: EnvironmentRow[]; page: number; size: number; total: number;
  }>;
}

export async function environmentById(project: number, id: number) {
  const result = await pageEnvironments({ project_id: project || undefined, id, size: 1 }, { silent: true });
  return result.items.find(item => item.id === id && (!project || (item.project_id ?? -1) === project));
}

export function listEnvironments(params?: { project_id?: number; keyword?: string }) {
  return http.get("/environments", { params }) as unknown as Promise<Environment[]>;
}

export function saveEnvironment(data: Record<string, unknown>) {
  return http.post("/environments", data, { silent: true } as Record<string, unknown>) as unknown as Promise<Environment>;
}

export function deleteEnvironment(id: number, revision: string) {
  return http.delete(`/environments/${id}`, { params: {expected_revision:revision} }) as unknown as Promise<{ deleted: boolean; id: number }>;
}

export function previewEnvironmentOwnership(projectId: number, page: number, config?: Record<string, unknown>) {
  return http.get("/environments/ownership/preview", {params: {project_id:projectId, page}, ...config}) as unknown as Promise<{
    project_id: number; project_name: string; total: number; writable_count: number; token_count: number; revision: string;
    protected_environments: number; page: number; size: number; resets: { id:number; name:string; reason:string }[];
  }>;
}

export function assignEnvironmentOwnership(projectId: number, revision: string, config?: Record<string, unknown>) {
  return http.post("/environments/ownership/assign", {
    project_id: projectId, expected_revision: revision, clear_tokens: true,
  }, config) as unknown as Promise<{
    assigned: number;
    project_id: number;
    project_name: string;
  }>;
}
