import ElementPlus from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import { ElMessage } from "element-plus";
import { createApp } from "vue";

import "element-plus/dist/index.css";
import "./styles.css";

import App from "./App.vue";
import router from "./router";

const app = createApp(App).use(router).use(ElementPlus, { locale: zhCn });
// 全局错误兜底：视图渲染异常不再白屏，改为提示并保留应用外壳
app.config.errorHandler = (error, _instance, info) => {
  console.error("[vue error]", info, error);
  ElMessage.error("页面渲染出现异常，请刷新重试（详细信息见浏览器控制台）");
};
app.mount("#app");
