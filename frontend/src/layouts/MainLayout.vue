<template>
  <div class="layout">
    <a v-if="!menuOpen" class="skip-link" href="#main-content">跳到主要内容</a>
    <div v-if="menuOpen" class="nav-mask" aria-hidden="true" @click="closeMenu" />
    <aside v-show="!narrow || menuOpen" id="app-navigation" class="sidebar" :class="{ collapsed }"
      aria-label="平台导航" @keydown.esc="closeMenu" @click="closeAfterLink($event)">
      <div class="brand-row">
        <router-link
          to="/"
          class="brand-link"
          title="返回工作台"
          aria-label="AI 自动化测试平台，返回工作台"
        >
          <span class="brand-mark" aria-hidden="true">
            <svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.35" stroke-linecap="round" stroke-linejoin="round">
              <path d="M4 9V5a1 1 0 0 1 1-1h5M20 15v4a1 1 0 0 1-1 1h-5" opacity=".72" />
              <path d="m4.5 14 4.3 4.2L19.6 6.3" />
            </svg>
          </span>
          <span v-if="!collapsed" class="brand-text">AI 自动化测试平台</span>
        </router-link>
        <button
          ref="closeButton"
          class="collapse-btn"
          :title="collapsed ? '展开导航' : '折叠导航'"
          :aria-label="collapsed ? '展开导航' : '折叠导航'"
          :aria-expanded="!collapsed"
          @click="toggleSidebar"
        >
          <PanelLeftOpen v-if="collapsed" :size="16" />
          <PanelLeftClose v-else :size="16" />
        </button>
      </div>

      <div class="nav-wrap" :class="{ 'has-overflow': navOverflow, 'at-bottom': navAtBottom }">
        <nav ref="navEl" class="nav-scroll" aria-label="主导航" @scroll.passive="updateNavState">
          <!-- 顶级菜单项 -->
          <router-link
            v-for="item in topItems"
            :key="item.path"
            :to="navigationTarget(item.path)"
            class="nav-item top"
            :class="{ active: isActive(item) }"
            :title="item.meta?.title"
            :aria-label="item.meta?.title"
            :aria-current="isActive(item) ? 'page' : undefined"
          >
            <component :is="itemIcon(item)" class="nav-icon" :size="18" aria-hidden="true" />
            <span v-if="!collapsed" class="nav-label">{{ item.meta?.title }}</span>
          </router-link>

          <!-- 一级分组（可折叠，状态记忆） -->
          <section v-for="group in groups" :key="group.name" class="nav-group">
            <button
              class="group-head"
              :class="{ current: route.meta.group === group.name }"
              :title="group.name"
              :aria-label="group.name"
              :aria-expanded="!collapsed && isOpen(group.name)"
              @click="toggleGroup(group.name)"
            >
              <component :is="groupIcon(group.name)" class="nav-icon" :size="collapsed ? 18 : 16" aria-hidden="true" />
              <span v-if="!collapsed" class="group-label">{{ group.name }}</span>
              <ChevronDown v-if="!collapsed" class="group-chevron" :class="{ open: isOpen(group.name) }" :size="14" />
            </button>

            <template v-if="!collapsed && isOpen(group.name)">
              <!-- 二级分组（如 Web UI 自动化） -->
              <template v-for="subgroup in subgroupsOf(group)" :key="subgroup.name">
                <div class="subgroup-title">
                  <Globe v-if="subgroup.name === 'Web UI 自动化'" :size="13" class="subgroup-icon" />
                  <Cable v-else-if="subgroup.name === 'API 自动化'" :size="13" class="subgroup-icon" />
                  <span>{{ subgroup.name }}</span>
                </div>
                <router-link
                  v-for="item in subgroup.items"
                  :key="item.path"
                  :to="navigationTarget(item.path)"
                  class="nav-item sub nested"
                  :class="{ active: isActive(item) }"
                  :aria-current="isActive(item) ? 'page' : undefined"
                >
                  <component :is="itemIcon(item)" class="nav-icon" :size="16" aria-hidden="true" />
                  <span class="nav-label">{{ item.meta?.title }}</span>
                </router-link>
              </template>
              <!-- 无二级分组的直接项 -->
              <router-link
                v-for="item in directItems(group)"
                :key="item.path"
                :to="navigationTarget(item.path)"
                class="nav-item sub"
                :class="{ active: isActive(item) }"
                :aria-current="isActive(item) ? 'page' : undefined"
              >
                <component :is="itemIcon(item)" class="nav-icon" :size="16" aria-hidden="true" />
                <span class="nav-label">{{ item.meta?.title }}</span>
              </router-link>
            </template>
          </section>
        </nav>
        <!-- 可滚动提示：仅当导航内容超出可视高度且未滚到底时出现；点击可向下滚动 -->
        <button
          v-if="navOverflow && !navAtBottom"
          type="button"
          class="nav-more-hint"
          aria-label="向下滚动查看更多导航项"
          @click="scrollNavDown"
        >
          <ChevronDown :size="13" aria-hidden="true" />
          <span>滚动查看更多</span>
        </button>
      </div>
    </aside>

    <div class="content" :inert="menuOpen">
      <header class="header">
        <button v-if="narrow" ref="openButton" class="collapse-btn" aria-label="打开导航"
          aria-controls="app-navigation" :aria-expanded="menuOpen" @click="openMenu">
          <Menu :size="20" />
        </button>
        <div class="head-title">
          <h1 class="title">{{ $route.meta.title }}</h1>
          <span v-if="$route.meta.subtitle" class="subtitle">{{ $route.meta.subtitle }}</span>
        </div>
        <div class="header-right">
          <span class="muted">个人本地工作台</span>
          <el-button text type="primary" @click="helpVisible = true">帮助与术语</el-button>
        </div>
      </header>
      <main id="main-content" class="main" tabindex="-1">
        <router-view />
      </main>
    </div>
    <HelpDrawer v-model="helpVisible" />
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import type { Component } from "vue";
import type { RouteRecordRaw } from "vue-router";
import {
  Bot,
  Boxes,
  ChartNoAxesCombined,
  ClipboardList,
  FileText,
  History,
  ListChecks,
  Monitor,
  ScanSearch,
  Server,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Target,
  Workflow,
  Zap,
  Cable,
  ChevronDown,
  ClipboardCheck,
  FlaskConical,
  FolderKanban,
  Gauge,
  Globe,
  LayoutDashboard,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Settings,
} from "lucide-vue-next";

import { qualityTarget } from "@/utils/qualityFlow";
import { apiNavigationTarget } from "@/utils/apiSelection";
import { provideDesignNavigation } from "@/composables/useDesignNavigation";
import HelpDrawer from "@/components/HelpDrawer.vue";
import { menuRoutes } from "@/router/routes";

const route = useRoute();
const designTarget = provideDesignNavigation();
function navigationTarget(path: string) {
  if (path===route.path && (path==="/reports" || path==="/quality")) return route.fullPath;
  return designTarget(path, route.path) ?? qualityTarget(path, route.path, route.query)
    ?? apiNavigationTarget(path, route.path, route.query.project_id);
}
const helpVisible = ref(false);

/** 一级分组固定顺序：体现「测试设计 → AI 处理与评测 → 自动化执行 → 质量分析」产品链路 */
const GROUP_ORDER = ["测试设计", "AI 评测", "自动化测试", "执行与质量", "系统配置"];

/** 分组图标映射（Lucide，一级分组统一风格） */
const GROUP_ICONS: Record<string, Component> = {
  测试设计: FlaskConical,
  "AI 评测": Gauge,
  自动化测试: Bot,
  执行与质量: ClipboardCheck,
  系统配置: Settings,
};

// 复用菜单路径，不依赖中文标题或页面排列顺序。
const ITEM_ICONS: Record<string, Component> = {
  "/": LayoutDashboard,
  "/projects": FolderKanban,
  "/documents": FileText,
  "/requirements": Sparkles,
  "/testpoints": Target,
  "/testcases": ClipboardList,
  "/evaluations": Gauge,
  "/e2e/environments": Monitor,
  "/e2e/scenarios": Workflow,
  "/e2e/source": ScanSearch,
  "/e2e/suites": Boxes,
  "/e2e/runs": History,
  "/executions": Zap,
  "/environments": Server,
  "/reports": ChartNoAxesCombined,
  "/quality": ShieldCheck,
  "/ai-config": SlidersHorizontal,
};

const topItems = computed(() => menuRoutes.filter((item) => !item.meta?.group));

const groups = computed(() => {
  const map = new Map<string, RouteRecordRaw[]>();
  for (const item of menuRoutes) {
    const group = item.meta?.group;
    if (!group) continue;
    if (!map.has(group)) map.set(group, []);
    map.get(group)!.push(item);
  }
  const ordered = [...GROUP_ORDER.filter((name) => map.has(name)), ...[...map.keys()].filter((name) => !GROUP_ORDER.includes(name))];
  return ordered.map((name) => ({ name, items: map.get(name)! }));
});

interface Subgroup {
  name: string;
  items: RouteRecordRaw[];
}

function subgroupsOf(group: { name: string; items: RouteRecordRaw[] }): Subgroup[] {
  const map = new Map<string, RouteRecordRaw[]>();
  for (const item of group.items) {
    const subgroup = item.meta?.subgroup;
    if (!subgroup) continue;
    if (!map.has(subgroup)) map.set(subgroup, []);
    map.get(subgroup)!.push(item);
  }
  return [...map.entries()].map(([name, items]) => ({ name, items }));
}

/** 未声明子组的直接项（避免与子组重复渲染） */
function directItems(group: { name: string; items: RouteRecordRaw[] }): RouteRecordRaw[] {
  return group.items.filter((item) => !item.meta?.subgroup);
}

function groupIcon(name: string): Component {
  return GROUP_ICONS[name] ?? Settings;
}

function itemIcon(item: RouteRecordRaw): Component {
  return ITEM_ICONS[item.path] ?? ListChecks;
}

function isActive(item: RouteRecordRaw): boolean {
  return route.path === item.path;
}

/** 分组展开状态：localStorage 记忆；导航到组内页面时父级自动展开 */
const STORAGE_PREFIX = "sidebar-group:";

function storedOpen(name: string): boolean {
  const value = localStorage.getItem(STORAGE_PREFIX + name);
  return value === "1";
}

const openState = ref<Record<string, boolean>>({});
for (const group of menuRoutes.map((item) => item.meta?.group).filter(Boolean)) {
  const name = String(group);
  openState.value[name] = storedOpen(name);
}

// A narrow window uses an overlay. Resizing must never change the desktop preference.
const compactMedia = window.matchMedia("(max-width: 720px)");
const narrow = ref(compactMedia.matches);
const menuOpen = ref(false);
const openButton = ref<HTMLButtonElement | null>(null);
const closeButton = ref<HTMLButtonElement | null>(null);
const desktopCollapsed = ref(localStorage.getItem("sidebar-collapsed") === "1");
const collapsed = computed(() => !narrow.value && desktopCollapsed.value);
watch(desktopCollapsed, (value) => localStorage.setItem("sidebar-collapsed", value ? "1" : "0"));

function resizeMenu() {
  narrow.value = compactMedia.matches;
  menuOpen.value = false;
}

async function openMenu() {
  menuOpen.value = true;
  await nextTick();
  closeButton.value?.focus();
  ensureActiveNavVisible();
  updateNavState();
}

async function closeMenu() {
  if (!menuOpen.value) return;
  menuOpen.value = false;
  await nextTick();
  openButton.value?.focus();
}

function closeAfterLink(event: MouseEvent) {
  if (event.target instanceof Element && event.target.closest("a")) void closeMenu();
}

function toggleSidebar() {
  if (narrow.value) void closeMenu();
  else desktopCollapsed.value = !desktopCollapsed.value;
}

watch(() => route.fullPath, () => void closeMenu());

// 深链和切页时展示当前入口，仍允许用户主动收起当前分组。
const closedHere = ref("");
watch(() => route.path, () => { closedHere.value = ""; });

function isOpen(name: string): boolean {
  if (route.meta.group === name) return closedHere.value !== name;
  return openState.value[name] ?? false;
}

function toggleGroup(name: string) {
  if (collapsed.value) {
    // 图标模式下点击分组：展开侧栏并展开该分组
    closedHere.value = "";
    desktopCollapsed.value = false;
    openState.value[name] = true;
    localStorage.setItem(STORAGE_PREFIX + name, "1");
    return;
  }
  const next = !isOpen(name);
  if (route.meta.group === name) closedHere.value = next ? "" : name;
  openState.value[name] = next;
  localStorage.setItem(STORAGE_PREFIX + name, next ? "1" : "0");
}

// ---------------- 导航可见性（F2）：压缩行高后 1366×768 / 1280×800 全量可见；
// 更矮的视口出现滚动条，并在底部给出「滚动查看更多」提示（可点击/可滚轮/可键盘）。
const navEl = ref<HTMLElement | null>(null);
const navOverflow = ref(false);
const navAtBottom = ref(true);
let navResizeObserver: ResizeObserver | null = null;

function updateNavState() {
  const el = navEl.value;
  if (!el) {
    navOverflow.value = false;
    navAtBottom.value = true;
    return;
  }
  const overflow = el.scrollHeight > el.clientHeight + 2;
  navOverflow.value = overflow;
  navAtBottom.value = !overflow || el.scrollTop + el.clientHeight >= el.scrollHeight - 4;
}

function scrollNavDown() {
  navEl.value?.scrollBy({ top: 160, behavior: "smooth" });
}

/** 深链/路由切换后把当前高亮项滚入可视区（不改变分组展开/记忆逻辑） */
function ensureActiveNavVisible() {
  const nav = navEl.value;
  if (!nav) return;
  const active = nav.querySelector<HTMLElement>(".nav-item.active, .group-head.current[aria-expanded=false]");
  if (!active) return;
  const navRect = nav.getBoundingClientRect();
  const itemRect = active.getBoundingClientRect();
  if (itemRect.top < navRect.top) {
    nav.scrollTop += itemRect.top - navRect.top - 4;
  } else if (itemRect.bottom > navRect.bottom) {
    nav.scrollTop += itemRect.bottom - navRect.bottom + 4;
  }
}

watch(
  [() => route.fullPath, collapsed, openState],
  async () => {
    await nextTick();
    ensureActiveNavVisible();
    updateNavState();
  },
  { deep: true },
);

onMounted(() => {
  ensureActiveNavVisible();
  updateNavState();
  if (typeof ResizeObserver !== "undefined" && navEl.value) {
    navResizeObserver = new ResizeObserver(() => updateNavState());
    navResizeObserver.observe(navEl.value);
  }
  compactMedia.addEventListener("change", resizeMenu);
  window.addEventListener("resize", updateNavState);
});

onBeforeUnmount(() => {
  navResizeObserver?.disconnect();
  compactMedia.removeEventListener("change", resizeMenu);
  window.removeEventListener("resize", updateNavState);
});
</script>

<style scoped>
.layout {
  display: flex;
  height: 100%;
  position: relative;
}
/* F2 无障碍：键盘首个 Tab 即可跳过整条侧栏直达主内容；仅 focus 时出现在左上角 */
.skip-link {
  position: absolute;
  top: 8px;
  left: 12px;
  z-index: 2000;
  padding: 8px 14px;
  border-radius: var(--radius-sm);
  background: var(--app-card-bg);
  color: var(--app-brand);
  font-size: 13px;
  font-weight: 600;
  text-decoration: none;
  box-shadow: var(--shadow-lg);
  transform: translateY(-160%);
  /* 无障碍：首 Tab 聚焦即刻可见（不做过渡动画，避免聚焦瞬间仍在视口外/半途） */
}
.skip-link:focus,
.skip-link:focus-visible {
  transform: translateY(0);
  outline: 2px solid var(--app-focus-ring);
  outline-offset: 2px;
}

.sidebar :focus-visible {
  outline-color: var(--app-sidebar-accent);
}
.sidebar {
  box-sizing: border-box;
  /* 17 个入口 + 5 组 + 2 子组，按可用高度在 27–36px 间缩放。 */
  --row: clamp(27px, 3.48vh, 36px);
  --group-space: clamp(4px, calc(4vh - 26.7px), 14px);
  width: 232px;
  flex-shrink: 0;
  background: var(--app-sidebar-bg);
  border-right: 1px solid var(--app-sidebar-border);
  display: flex;
  flex-direction: column;
  transition: width 0.18s ease;
}
.sidebar.collapsed {
  width: 64px;
}
.brand-row {
  height: 56px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 12px 0 16px;
  border-bottom: 1px solid var(--app-sidebar-line);
  flex-shrink: 0;
  white-space: nowrap;
}
.brand-link, .brand-mark, .collapse-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
}
.brand-link {
  text-decoration: none;
  gap: 9px;
}
.brand-text {
  font-size: 15px;
  font-weight: 700;
  color: var(--app-sidebar-brand-text);
}
.brand-mark {
  width: 30px;
  height: 30px;
  background: var(--app-brand);
  color: var(--app-on-brand);
}
.brand-mark svg {
  flex: none;
  stroke: var(--app-on-brand);
}
.collapse-btn {
  width: 28px;
  height: 28px;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--app-sidebar-group-text);
  cursor: pointer;
}
.collapse-btn:hover {
  background: var(--app-sidebar-hover-bg);
  color: var(--app-sidebar-active-text);
}
.collapsed .brand-row {
  padding: 12px 0 6px;
  flex-direction: column;
  height: auto;
  gap: 8px;
}
/* F2：导航可见性——压缩行高/间距，1366×768 与 1280×800 下全部菜单可见；
 * 更矮视口由 .nav-scroll 滚动 + .nav-more-hint 明确提示。 */
.nav-wrap {
  position: relative;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.nav-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 8px 10px;
  scrollbar-width: thin;
  scrollbar-color: var(--app-sidebar-scrollbar) transparent;
  overscroll-behavior: contain;
}
.nav-scroll::-webkit-scrollbar {
  width: 6px;
}
.nav-scroll::-webkit-scrollbar-thumb {
  background: var(--app-sidebar-scrollbar);
  border-radius: 3px;
}
.nav-scroll::-webkit-scrollbar-track {
  background: transparent;
}
/* 底部渐隐：仅当导航溢出且未滚到底时出现（不拦截点击，避免遮挡末项） */
.nav-wrap.has-overflow:not(.at-bottom)::after {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 1;
  height: 40px;
  background: linear-gradient(to bottom, transparent 0%, var(--app-sidebar-bg) 86%);
  pointer-events: none;
}
/* 可滚动提示胶囊：居中浮在渐隐上，点击/回车向下滚动一屏；不整行拦截末项点击 */
.nav-more-hint {
  position: absolute;
  left: 50%;
  bottom: 8px;
  z-index: 2;
  transform: translateX(-50%);
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 10px;
  border: 1px solid var(--app-sidebar-line);
  border-radius: 999px;
  background: var(--app-sidebar-bg);
  color: var(--app-sidebar-text-hover);
  font-size: 12px;
  line-height: 16px;
  white-space: nowrap;
  cursor: pointer;
  box-shadow: var(--shadow-md);
}
.nav-more-hint:hover {
  color: var(--app-sidebar-brand-text);
  border-color: var(--app-sidebar-accent);
}
.nav-item, .group-head, .subgroup-title {
  display: flex;
  align-items: center;
  gap: 10px;
  white-space: nowrap;
}
.nav-item, .group-head {
  border-radius: 7px;
  padding: 0 12px;
  position: relative;
  transition: color .14s ease, background-color .14s ease;
}
.nav-item {
  height: var(--row);
  color: var(--app-sidebar-text);
  font-size: 14px;
  text-decoration: none;
  overflow: hidden;
}
.nav-item.top {
  height: calc(var(--row) + 7px);
  font-weight: 550;
}
.nav-item:hover, .group-head:hover {
  background: var(--app-sidebar-hover-bg);
  color: var(--app-sidebar-text-hover);
}
.nav-icon {
  flex-shrink: 0;
  color: var(--app-sidebar-icon);
  stroke-width: 1.8;
}
.nav-item:hover .nav-icon, .group-head:hover .nav-icon {
  color: var(--app-sidebar-accent);
}
.nav-item.active, .group-head.current[aria-expanded="false"] {
  background: var(--app-sidebar-active-bg);
  color: var(--app-sidebar-active-text);
  font-weight: 600;
}
.nav-item.active .nav-icon, .group-head.current .nav-icon {
  color: var(--app-sidebar-accent);
}
.nav-item.active::before, .group-head.current[aria-expanded="false"]::before {
  content: "";
  position: absolute;
  left: 0;
  height: 55%;
  width: 3px;
  border-radius: 3px;
  background: var(--app-sidebar-accent);
}
.nav-label {
  overflow: hidden;
  text-overflow: ellipsis;
}
.nav-group {
  margin-top: var(--group-space);
}
.group-head {
  width: 100%;
  height: calc(var(--row) + 1px);
  border: none;
  background: transparent;
  color: var(--app-sidebar-group-text);
  font: 600 13px var(--app-font-family);
  letter-spacing: .45px;
  cursor: pointer;
  text-align: left;
}
.group-chevron {
  margin-left: auto;
  transition: transform .15s;
  transform: rotate(-90deg);
}
.group-chevron.open {
  transform: rotate(0);
}
.subgroup-title {
  height: var(--row);
  color: var(--app-sidebar-group-text);
  font-weight: 550;
  font-size: 13px;
  padding-left: 13px;
}
.subgroup-icon {
  color: var(--app-sidebar-icon);
}
.nav-item.nested {
  margin-left: 20px;
  padding-left: 13px;
}
.nav-item.nested:not(.active)::before {
  content: "";
  position: absolute;
  left: 0;
  height: 100%;
  width: 1px;
  background: var(--app-sidebar-line);
}
.collapsed .group-head, .collapsed .nav-item {
  height: 41px;
  padding: 0;
  justify-content: center;
}
.collapsed .nav-group {
  margin-top: 4px;
}
@media (prefers-reduced-motion: reduce) {
  .sidebar, .group-chevron, .nav-item, .group-head { transition: none; }
}
.content {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 56px;
  padding: 0 24px;
  border-bottom: 1px solid var(--app-border);
  background: var(--app-card-bg);
  flex-shrink: 0;
}
.head-title {
  display: flex;
  align-items: baseline;
  gap: 10px;
  min-width: 0;
}
.title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.35;
  color: var(--app-text-primary);
}
.subtitle {
  font-size: 12px;
  color: var(--app-text-secondary); /* F2：信息性副标题改可读色（原 muted 2.56:1） */
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.header-right {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-shrink: 0;
}
.muted {
  font-size: 13px;
  color: var(--app-text-secondary); /* F2：「个人本地工作台」等页头信息可读（原 muted 2.56:1） */
}
.main {
  flex: 1;
  overflow-y: auto;
  padding: 0;
  background: var(--app-bg);
}
/* skip-link 落点：main 以 tabindex=-1 接收焦点，不额外绘制整页大边框 */
.main:focus,
.main:focus-visible {
  outline: none;
}
@media (max-width: 720px) {
  .nav-mask { position: fixed; inset: 0; background: var(--el-overlay-color-lighter); z-index: 1998; }
  .sidebar { position: fixed; inset: 0 auto 0 0; max-width: 90vw; z-index: 1999; transition: none; }
  .header { padding: 0 12px; gap: 8px; }
  .header .collapse-btn { flex: none; width: 36px; height: 36px; }
  .head-title { flex: 1; }
  .header-right .muted, .subtitle { display: none; }
  .main :deep(.page) { padding-inline: 12px; }
}
</style>
