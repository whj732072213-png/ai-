<template>
  <details v-if="project && project > 0 && items?.length" class="related-checks">
    <summary>可一起核对的需求（{{ items.length }}）<span>只读参考</span></summary>
    <p>按原文中的业务动作提示。另页查看，先核对对象和版本，答复不会跨需求写入。</p>
    <div v-for="item in items" :key="item.id" class="related-item">
      <router-link :to="{name:'requirements',query:{project_id:project,requirement_id:item.id}}"
        target="_blank" rel="noopener noreferrer">{{ item.title }} · 编号 {{ item.id }}</router-link>
      <p>{{ item.reason }}</p>
    </div>
  </details>
</template>

<script setup lang="ts">
import type { RelatedCheck } from "@/api/preparation";

defineProps<{ project:number | null; items?:RelatedCheck[] }>();
</script>

<style scoped>
.related-checks { margin:10px 0; padding:0 12px; border:1px solid var(--app-border); border-radius:8px;
  font-size:14px; line-height:1.6; overflow-wrap:anywhere; }
summary { cursor:pointer; padding:10px 0; color:var(--app-brand); font-weight:600; }
summary span { margin-left:8px; color:var(--app-text-secondary); font-size:13px; font-weight:400; }
p { margin:0 0 9px; color:var(--app-text-secondary); }
.related-item { border-top:1px solid var(--app-border); padding-top:8px; }
a { display:inline-block; padding:4px 0; color:var(--app-brand); text-underline-offset:3px; }
</style>
