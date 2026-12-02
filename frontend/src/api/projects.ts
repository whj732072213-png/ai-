import http from "./http";

export interface Project {
  id: number;
  name: string;
  description: string;
  system_url: string;
  status: string;
  documents: number;
  requirements: number;
  testpoints: number;
  testcases: number;
}

export interface ProjectPage {
  items: Project[];
  total: number;
  page: number;
  size: number;
}

export function listProjects(params?: Record<string, unknown>) {
  return http.get("/projects", { params }) as unknown as Promise<ProjectPage>;
}

export function createProject(data: Record<string, unknown>) {
  return http.post("/projects", data) as unknown as Promise<Project>;
}

export function updateProject(id: number, data: Record<string, unknown>) {
  return http.patch(`/projects/${id}`, data) as unknown as Promise<Project>;
}

export function deleteProject(id: number, confirm = false) {
  return http.delete(`/projects/${id}`, { params: { confirm } }) as unknown as Promise<{
    deleted: boolean;
    requires_confirm?: boolean;
    affected?: Record<string, number>;
  }>;
}

export function getProjectStats(id: number) {
  return http.get(`/projects/${id}/stats`) as unknown as Promise<Record<string, number>>;
}
