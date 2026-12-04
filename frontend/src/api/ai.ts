import http from "./http";

export function getAiConfig() {
  return http.get("/ai/config") as unknown as Promise<Record<string, any>>;
}

export function saveAiConfig(data: Record<string, unknown>) {
  return http.put("/ai/config", data) as unknown as Promise<Record<string, any>>;
}

export function testAiConnection(data?: Record<string, unknown>) {
  return http.post("/ai/test-connection", data ?? {}) as unknown as Promise<{
    ok: boolean;
    latency_ms: number;
    error?: string;
  }>;
}

export function testAiEmbedding(data?: Record<string, unknown>) {
  return http.post("/ai/test-embedding", data ?? {}) as unknown as Promise<{
    ok: boolean;
    latency_ms: number;
    model?: string;
    dimension?: number;
    error?: string;
  }>;
}

export function listPrompts(params?: Record<string, unknown>) {
  return http.get("/ai/prompts", { params }) as unknown as Promise<Record<string, any>[]>;
}

export function createPrompt(data: Record<string, unknown>) {
  return http.post("/ai/prompts", data) as unknown as Promise<Record<string, any>>;
}

export function updatePrompt(id: number, data: Record<string, unknown>) {
  return http.patch(`/ai/prompts/${id}`, data) as unknown as Promise<Record<string, any>>;
}

export function listCallLogs(params?: Record<string, unknown>) {
  return http.get("/ai/call-logs", { params }) as unknown as Promise<{
    items: Record<string, any>[];
    total: number;
    page: number;
    size: number;
  }>;
}
