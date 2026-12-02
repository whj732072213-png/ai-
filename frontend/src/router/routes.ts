import type { RouteRecordRaw } from "vue-router";

import MainLayout from "@/layouts/MainLayout.vue";

declare module "vue-router" {
  interface RouteMeta {
    title: string;
    group?: string;
  }
}

export const menuRoutes: RouteRecordRaw[] = [
  {
    path: "/",
    name: "dashboard",
    component: () => import("@/views/DashboardView.vue"),
    meta: { title: "工作台", group: "概览" },
  },
  {
    path: "/projects",
    name: "projects",
    component: () => import("@/views/ProjectsView.vue"),
    meta: { title: "项目管理", group: "概览" },
  },
  {
    path: "/documents",
    name: "documents",
    component: () => import("@/views/DocumentsView.vue"),
    meta: { title: "文档中心", group: "测试设计" },
  },
  {
    path: "/requirements",
    name: "requirements",
    component: () => import("@/views/RequirementsView.vue"),
    meta: { title: "AI 需求分析", group: "测试设计" },
  },
  {
    path: "/testpoints",
    name: "testpoints",
    component: () => import("@/views/TestpointsView.vue"),
    meta: { title: "测试点管理", group: "测试设计" },
  },
  {
    path: "/testcases",
    name: "testcases",
    component: () => import("@/views/TestcasesView.vue"),
    meta: { title: "测试用例管理", group: "测试设计" },
  },
  {
    path: "/evaluations",
    name: "evaluations",
    component: () => import("@/views/EvaluationsView.vue"),
    meta: { title: "AI 评测中心", group: "测试设计" },
  },
  {
    path: "/environments",
    name: "environments",
    component: () => import("@/views/EnvironmentsView.vue"),
    meta: { title: "环境管理", group: "配置" },
  },
  {
    path: "/executions",
    name: "executions",
    component: () => import("@/views/ExecutionsView.vue"),
    meta: { title: "执行中心", group: "测试执行" },
  },
  {
    path: "/quality",
    name: "quality",
    component: () => import("@/views/QualityView.vue"),
    meta: { title: "质量检查", group: "测试执行" },
  },
  {
    path: "/ai-config",
    name: "ai-config",
    component: () => import("@/views/AiConfigView.vue"),
    meta: { title: "AI 配置", group: "配置" },
  },
];

const routes: RouteRecordRaw[] = [
  {
    path: "/",
    component: MainLayout,
    children: [
      ...menuRoutes,
      {
        // 兜底路由：未知 URL 显示 404 而不是空白页；不进入 menuRoutes，不出现在侧边栏
        path: "/:pathMatch(.*)*",
        name: "not-found",
        component: () => import("@/views/NotFoundView.vue"),
        meta: { title: "页面不存在" },
      },
    ],
  },
];

export default routes;
