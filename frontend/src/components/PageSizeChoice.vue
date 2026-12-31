<template>
  <el-select class="page-size-choice" :aria-label="label" :model-value="value" :size="small?'small':'default'"
    :validate-event="false" @change="emit('change',$event)">
    <el-option v-for="size in [20,50,100]" :key="size" :value="size" :label="size+'条/页'" />
  </el-select>
</template>

<script setup lang="ts">
// el-pagination 内置 sizes 不向下拉框传递名称。用其默认插槽为各份列表标明用途。
defineProps<{label:string; value:number; small?:boolean}>();
const emit=defineEmits<{change:[size:number]}>();
</script>

<style scoped>
.page-size-choice { width:114px; flex-shrink:0; }
</style>
