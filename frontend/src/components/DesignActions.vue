<template>
  <el-dropdown ref="dropdown" trigger="click" placement="bottom-end" :hide-on-click="true" @visible-change="watchEscape">
    <el-button ref="trigger" link class="design-more" :title="'更多操作 · '+label">
      更多<el-icon aria-hidden="true"><ArrowDown /></el-icon>
    </el-button>
    <template #dropdown>
      <el-dropdown-menu class="design-menu">
        <slot />
        <el-dropdown-item v-if="allowDelete" divided class="remove-action" @click="$emit('remove')">删除</el-dropdown-item>
      </el-dropdown-menu>
    </template>
  </el-dropdown>
</template>

<script setup lang="ts">
import { ArrowDown } from "@element-plus/icons-vue";
import { onUnmounted, ref } from "vue";

defineProps<{label:string;allowDelete?:boolean}>();
defineEmits<{remove:[]}>();
const dropdown=ref<{handleClose:()=>void}>();
const trigger=ref<{$el:HTMLElement}>();
// Escape can arrive before Element Plus moves focus from the trigger into the menu.
function closeOnEscape(event:KeyboardEvent) {
  if (event.key!=="Escape") return;
  event.preventDefault();
  event.stopPropagation();
  dropdown.value?.handleClose();
  trigger.value?.$el.focus({preventScroll:true});
}
function watchEscape(open:boolean) {
  if (open) window.addEventListener("keydown",closeOnEscape,true);
  else window.removeEventListener("keydown",closeOnEscape,true);
}
onUnmounted(()=>watchEscape(false));
</script>

<style scoped>
.design-more { display:inline-flex; min-height:30px; color:var(--app-text-secondary); gap:4px; }
.design-more .el-icon { margin-left:3px; font-size:12px; }
.design-menu :deep(.el-dropdown-menu__item) { min-height:34px; line-height:1.4; }
.design-menu :deep(.el-dropdown-menu__item.remove-action) { color:var(--app-danger-text); }
@media (max-width:900px) {
  .design-menu :deep(.el-dropdown-menu__item) { min-height:42px; }
}
</style>
