<template>
  <nav v-if="links.length" class="module-navigation" aria-label="同一文档的需求">
    <span>切换需求</span>
    <button type="button" v-for="{item,current,to} in links" :key="item.id"
      :aria-current="current ? 'step' : undefined" :disabled="current || disabled" @click="router.push(to)">
      {{item.title}} · {{reviewLabel(item.review_status)}}
    </button>
  </nav>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useRouter } from "vue-router";
import type { Requirement } from "@/api/requirements";
import { moduleLinks, type DesignScope } from "@/utils/designFlow";
import { reviewLabel } from "@/utils/labels";

const props=defineProps<{scope:DesignScope;requirements:Requirement[];disabled?:boolean}>();
const router=useRouter();
const links=computed(()=>moduleLinks(props.scope,props.requirements));
</script>

<style scoped>
.module-navigation {display:flex;align-items:center;flex-wrap:wrap;gap:6px 8px;font-size:13px;margin:8px 0 12px;color:var(--app-text-secondary)}
button {font:inherit;cursor:pointer;max-width:100%;overflow-wrap:anywhere;line-height:1.5;text-align:left;
  border-radius:6px;border:1px solid var(--app-border);background:transparent;color:var(--app-brand);
  min-height:34px;padding:5px 10px}
button:enabled:hover {border-color:currentColor}
button:disabled {color:var(--app-text-secondary);cursor:default}
button[aria-current] {background:var(--app-fill);font-weight:600;color:var(--app-text)}
@media(max-width:600px){button {min-height:40px}.module-navigation>span{flex-basis:100%}}
</style>
