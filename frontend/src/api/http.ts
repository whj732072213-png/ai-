import axios from "axios";
import { ElMessage } from "element-plus";

const http = axios.create({
  baseURL: import.meta.env.VITE_API_BASE || "/api",
  timeout: 120000,
});

http.interceptors.response.use(
  (response) => response.data,
  (error) => {
    // silent：调用方声明「正常态失败不需要全局错误提示」（如首载探测、已删除实体名称解析等）
    if (error && typeof error === "object") {
      (error as Record<string, unknown>).__apiMessageShown = true;
      const config = (error as Record<string, unknown>)?.config as Record<string, unknown> | undefined;
      if (Boolean(config?.silent)) {
        return Promise.reject(error);
      }
    }
    const detail = error?.response?.data?.detail;
    let message: string;
    if (Array.isArray(detail)) {
      // FastAPI 422 RequestValidationError：detail 为 [{loc, msg, type}]，拼成可读中文
      message = detail.map((d: any) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("；");
    } else if (typeof detail === "string") {
      message = detail;
    } else if (detail && typeof detail === "object") {
      // 业务校验错误统一形态 {message, errors[]}（如「网络目标校验失败」+ 明细数组）
      const detailMessage = typeof (detail as any).message === "string" ? (detail as any).message : "";
      const detailErrors = Array.isArray((detail as any).errors) ? (detail as any).errors : [];
      message =
        [detailMessage, ...detailErrors.map((item: unknown) => String(item))].filter(Boolean).join("：") ||
        "请求失败";
    } else {
      const status = error?.response?.status;
      message = status ? `请求失败（HTTP ${status}）` : error?.message || "请求失败";
    }
    ElMessage.error(message);
    return Promise.reject(error);
  },
);

export default http;
