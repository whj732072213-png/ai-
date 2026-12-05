<template>
  <el-container class="layout">
    <el-aside width="220px" class="aside">
      <div class="brand">AI 测试平台</div>
      <el-menu router :default-active="$route.path" class="menu">
        <template v-for="group in groups" :key="group.name">
          <div class="menu-group-title">{{ group.name }}</div>
          <el-menu-item v-for="item in group.routes" :key="item.path" :index="item.path">
            {{ item.meta?.title }}
          </el-menu-item>
        </template>
      </el-menu>
    </el-aside>
    <el-container>
      <el-header class="header">
        <span class="title">{{ $route.meta.title }}</span>
        <span class="muted">个人本地工作台</span>
      </el-header>
      <el-main class="main">
        <router-view />
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { RouteRecordRaw } from "vue-router";

import { menuRoutes } from "@/router/routes";

const GROUP_ORDER = ["概览", "测试设计", "测试执行", "配置"];

const groups = computed(() => {
  const map = new Map<string, RouteRecordRaw[]>();
  for (const route of menuRoutes) {
    const group = route.meta?.group || "其他";
    if (!map.has(group)) {
      map.set(group, []);
    }
    map.get(group)!.push(route);
  }
  const ordered = [...GROUP_ORDER.filter((g) => map.has(g)), ...[...map.keys()].filter((g) => !GROUP_ORDER.includes(g))];
  return ordered.map((name) => ({ name, routes: map.get(name)! }));
});
</script>

<style scoped>
.layout {
  height: 100%;
}
.aside {
  background: #1f2d3d;
  color: #fff;
  display: flex;
  flex-direction: column;
}
.brand {
  height: 64px;
  line-height: 64px;
  text-align: center;
  font-size: 17px;
  font-weight: 600;
  letter-spacing: 1px;
  color: #fff;
  border-bottom: 1px solid #2c3e50;
}
.menu {
  border-right: none;
  background: transparent;
  flex: 1;
}
.menu-group-title {
  padding: 14px 20px 6px;
  font-size: 12px;
  color: #6b7a8d;
  letter-spacing: 1px;
}
.menu :deep(.el-menu-item) {
  color: #c0c4cc;
}
.menu :deep(.el-menu-item.is-active) {
  color: #fff;
  background: #409eff;
}
.header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 64px;
  padding: 0 24px;
  border-bottom: 1px solid #ebeef5;
  background: #fff;
}
.title {
  font-size: 16px;
  font-weight: 600;
  color: #303133;
}
.main {
  padding: 0;
  background: #f5f7fa;
}
</style>
