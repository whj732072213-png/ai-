import http from "./http";

export interface Environment {
  id: number;
  name: string;
  base_url: string;
  allow_hosts: string[];
  timeout: number;
  max_response_bytes: number;
}

export function listEnvironments() {
  return http.get("/environments") as unknown as Promise<Environment[]>;
}

export function saveEnvironment(data: Record<string, unknown>) {
  return http.post("/environments", data) as unknown as Promise<Environment>;
}
