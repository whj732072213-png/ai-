import { createRouter, createWebHistory } from "vue-router";

import routes from "./routes";

const router = createRouter({
  history: createWebHistory(),
  routes,
});

router.afterEach((to) => {
  const title = (to.meta?.title as string) || "";
  document.title = title ? `${title} · AI 自动化测试平台` : "AI 自动化测试平台";
});

export default router;
