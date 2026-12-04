import axios from "axios";
import { ElMessage } from "element-plus";

const http = axios.create({
  baseURL: import.meta.env.VITE_API_BASE || "/api",
  timeout: 120000,
});

http.interceptors.response.use(
  (response) => response.data,
  (error) => {
    const detail = error?.response?.data?.detail;
    let message: string;
    if (Array.isArray(detail)) {
      // FastAPI 422 RequestValidationError：detail 为 [{loc, msg, type}]，拼成可读中文
      message = detail.map((d: any) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("；");
    } else if (typeof detail === "string") {
      message = detail;
    } else {
      message = error?.message || "请求失败";
    }
    ElMessage.error(message);
    // 标记接口错误已提示：页面 onMounted 等异步钩子的 rejection 会再进 Vue errorHandler，
    // 避免同一个失败被重复提示成「页面渲染出现异常」。
    if (error && typeof error === "object") {
      (error as Record<string, unknown>).__apiMessageShown = true;
    }
    return Promise.reject(error);
  },
);

export default http;
