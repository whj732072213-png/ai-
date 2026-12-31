import type { RouteRecordRaw } from "vue-router";

import MainLayout from "@/layouts/MainLayout.vue";

declare module "vue-router" {
  interface RouteMeta {
    title: string;
    /** 一级分组名；不设置为顶级菜单项（工作台/项目管理） */
    group?: string;
    /** 二级分组名（如「Web UI 自动化」） */
    subgroup?: string;
    /** 页头副标题（导航消歧，如「接口自动化」与「浏览器自动化」） */
    subtitle?: string;
    /** 顶级菜单项的 Lucide 图标名（分组图标按组名在 MainLayout 统一映射） */
    icon?: string;
  }
}

/**
 * 菜单结构体现产品体系（设计 → AI 处理与评测 → 自动化执行 → 质量分析）：
 * 工作台 / 项目管理（顶级）→ 测试设计 → AI 评测 → 自动化测试（Web UI 自动化）→ 执行与质量 → 系统配置。
 * 仅改 meta（分组/子分组/副标题），路由 path 与页面组件不变。
 */
export const menuRoutes: RouteRecordRaw[] = [
  {
    path: "/",
    name: "dashboard",
    component: () => import("@/views/DashboardView.vue"),
    meta: { title: "工作台", icon: "layout-dashboard" },
  },
  {
    path: "/projects",
    name: "projects",
    component: () => import("@/views/ProjectsView.vue"),
    meta: { title: "项目管理", icon: "folder-kanban" },
  },
  // ---- 测试设计 ----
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
  // ---- AI 评测 ----
  {
    path: "/evaluations",
    name: "evaluations",
    component: () => import("@/views/EvaluationsView.vue"),
    meta: { title: "AI 评测中心", group: "AI 评测" },
  },
  // ---- 自动化测试 · Web UI 自动化 ----
  {
    path: "/e2e/environments",
    name: "e2e-environments",
    component: () => import("@/views/E2EEnvironmentsView.vue"),
    meta: { title: "测试环境", group: "自动化测试", subgroup: "Web UI 自动化", subtitle: "浏览器自动化 · 被测网站与登录配置" },
  },
  {
    path: "/e2e/scenarios",
    name: "e2e-scenarios",
    component: () => import("@/views/E2EScenariosView.vue"),
    meta: { title: "测试场景", group: "自动化测试", subgroup: "Web UI 自动化", subtitle: "浏览器自动化 · 业务流程与验证步骤" },
  },
  {
    path: "/e2e/source",
    name: "e2e-source",
    component: () => import("@/views/E2ESourceView.vue"),
    meta: { title: "智能发现", group: "自动化测试", subgroup: "Web UI 自动化", subtitle: "浏览器自动化 · 从源码自动发现冒烟路径" },
  },
  {
    path: "/e2e/suites",
    name: "e2e-suites",
    component: () => import("@/views/E2ESuitesView.vue"),
    meta: { title: "测试套件", group: "自动化测试", subgroup: "Web UI 自动化", subtitle: "浏览器自动化 · 场景组合与顺序" },
  },
  {
    path: "/e2e/runs",
    name: "e2e-runs",
    component: () => import("@/views/E2ERunsView.vue"),
    meta: { title: "执行记录", group: "自动化测试", subgroup: "Web UI 自动化", subtitle: "浏览器自动化 · 套件执行历史与报告" },
  },
  // ---- 执行与质量 ----
  {
    path: "/executions",
    name: "executions",
    component: () => import("@/views/ExecutionsView.vue"),
    meta: { title: "接口回归", group: "自动化测试", subgroup: "API 自动化", subtitle: "接口自动化 · 精确选例、执行与历史" },
  },
  {
    path: "/reports",
    name: "reports",
    component: () => import("@/views/ReportsView.vue"),
    meta: { title: "需求覆盖报告", group: "执行与质量", subtitle: "需求 → 测试点 → 用例 → 场景 → 执行 → 证据" },
  },
  {
    path: "/quality",
    name: "quality",
    component: () => import("@/views/QualityView.vue"),
    meta: { title: "质量检查", group: "执行与质量" },
  },
  // ---- 系统配置 ----
  {
    path: "/environments",
    name: "environments",
    component: () => import("@/views/EnvironmentsView.vue"),
    meta: { title: "接口环境", group: "自动化测试", subgroup: "API 自动化", subtitle: "接口（API）自动化执行目标" },
  },
  {
    path: "/ai-config",
    name: "ai-config",
    component: () => import("@/views/AiConfigView.vue"),
    meta: { title: "AI 配置", group: "系统配置" },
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
