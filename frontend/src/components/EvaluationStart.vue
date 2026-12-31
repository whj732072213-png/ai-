<template>
  <section class="start" aria-live="polite">
    <template v-if="!project || project < 0">
      <h3>先检查一批用例</h3>
      <p>在顶部选一个项目，就能看到可检查的用例、需求和测试点。也可以在下一步选项目。</p>
      <el-button type="primary" @click="emit('start')">开始规则检查</el-button>
    </template>
    <el-skeleton v-else-if="busy" :rows="2" animated aria-label="正在核对项目内容" />
    <template v-else-if="first">
      <h3>可以先检查 {{ first.total }} 条{{ first.label }}</h3>
      <p>{{ first.guide }}{{ first.total > 500
        ? '下一步可以随机抽取 200 条，也可以分组检查，每组最多 500 条。'
        : '下一步点「全选 ' + first.total + ' 条」或勾选需要的内容，再点「创建并执行」。' }}</p>
      <div class="actions">
        <el-button type="primary" @click="emit('start', first.key)">开始规则检查</el-button>
        <div v-if="choices.length > 1" class="other-targets">
          <span>也可检查</span>
          <el-button v-for="item in choices.slice(1)" :key="item.key" link type="primary" @click="emit('start', item.key)">
            {{ item.total }} 条{{ item.label }}
          </el-button>
        </div>
      </div>
    </template>
    <template v-else-if="failed">
      <h3>暂时无法读取可检查的数量</h3>
      <p>可以重新读取，也可直接进入选取页面。</p>
      <el-button type="primary" @click="load">重新读取</el-button>
      <el-button @click="emit('start')">开始规则检查</el-button>
    </template>
    <template v-else>
      <h3>这个项目还没有可检查的内容</h3>
      <p>先录入一条需求。有了需求就能检查描述和依据，无需等到用例生成。</p>
      <el-button type="primary" @click="emit('prepare')">去整理需求</el-button>
      <el-button @click="load">重新读取</el-button>
    </template>
    <p v-if="!project || project < 0 || first" class="muted">默认不调用模型，不改原数据。规则通过后仍需实际验证业务。</p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { listEvaluationCandidates } from "@/api/evaluations";
import { countEvaluationTargets, evaluationTargets as targets } from "@/utils/evaluationTargets";

const props = defineProps<{ project: number | null }>();
const emit = defineEmits<{ start: [target?: string]; prepare: [] }>();
const busy = ref(false);
const failed = ref(false);
const choices = ref<(typeof targets[number] & { total:number })[]>([]);
const first = computed(() => choices.value[0]);

// 只在尚无评测记录的项目挂载。沿用选取窗口的有效范围，每类只请求一行及总数。
async function load() {
  const project = props.project;
  if (!project || project < 0 || busy.value) return;
  busy.value = true;
  failed.value = false;
  const counts = await countEvaluationTargets(key =>
    listEvaluationCandidates({ project_id:project, target_type:key, page:1, size:1 }));
  choices.value = targets.flatMap(item => {
    const total = counts[item.key];
    return total ? [{ ...item, total }] : [];
  });
  failed.value = targets.some(item => counts[item.key] === undefined);
  busy.value = false;
}
void load();
</script>

<style scoped>
.start {font-size:14px}
h3 {margin:0;font-size:17px}
p {margin:6px 0 16px}
.actions,.other-targets {display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.actions .el-button {margin:0}
.other-targets {gap:6px 10px}
@media (max-width:620px) { .other-targets {flex-basis:100%} }
.actions span,.muted {color:var(--app-text-secondary)}
.muted {margin:10px 0 0}
</style>
