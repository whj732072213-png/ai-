import ElementPlus from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import { ElMessage } from "element-plus";
import { createApp } from "vue";

import "element-plus/dist/index.css";
import "./styles.css";

import App from "./App.vue";
import router from "./router";

const app = createApp(App).use(router).use(ElementPlus, { locale: zhCn });
// 全局错误兜底：视图渲染异常不再白屏，改为提示并保留应用外壳。
// 注意：接口错误已由 http 拦截器按具体原因提示过，这里只对真正的前端渲染/逻辑错误兜底，
// 避免 onMounted 里的接口失败被重复弹成「页面渲染出现异常」，误导用户。
app.config.errorHandler = (error, _instance, info) => {
  console.error("[vue error]", info, error);
  if (error && typeof error === "object" && (error as Record<string, unknown>).__apiMessageShown) {
    return;
  }
  ElMessage.error("页面渲染出现异常，请刷新重试（详细信息见浏览器控制台）");
};
app.mount("#app");
