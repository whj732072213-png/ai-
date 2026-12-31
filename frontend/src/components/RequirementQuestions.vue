<template>
  <details v-if="model.summary" ref="panel" class="review-questions" :class="{ pending: model.notice }">
    <summary ref="heading">
      <span class="question-heading"><strong>{{ model.summary }}</strong><span class="question-toggle" aria-hidden="true" /></span>
      <span v-if="model.preview" class="preview">{{ sanitizeUserText(model.preview) }}</span>
    </summary>
    <div class="linked-questions">
      <template v-if="model.tasks.length">
        <h4>正式澄清 · 质疑点</h4>
        <p v-if="model.hasSheet" class="hint">写下答复后，请核对确认人和出处，再决定是否标为已解决。</p>
        <section v-for="row in model.tasks" :key="row.id">
          <div class="tags">
            <el-tag size="small" :type="clarificationStatusTagType(row.status)">{{ clarificationStatusLabel(row.status) }}</el-tag>
            <el-tag size="small" :type="clarificationTagType(row.kind)">{{ clarificationLabel(row.kind) }}</el-tag>
          </div>
          <strong>{{ sanitizeUserText(row.question) }}</strong>
          <p v-if="row.preparation_answer">准备单答复　{{ row.preparation_answer }}</p>
          <small class="hint">{{ clarificationReasonText(row.reason_text || row.reason, row.kind) }}</small>
          <div class="actions">
            <template v-if="row.status === 'open'">
              <el-button link type="primary" :disabled="disabled" @click="emit('resolve', row, 'resolved')">已解决</el-button>
              <el-button link type="info" :disabled="disabled" @click="emit('resolve', row, 'closed')">忽略</el-button>
            </template>
            <el-button v-else link type="primary" :disabled="disabled" @click="emit('resolve', row, 'open')">重新打开</el-button>
            <el-button v-if="row.kind === 'duplicate' && row.reason?.startsWith('duplicate_of=')" link type="warning"
              :disabled="disabled" @click="emit('merge', row)">合并到 {{ targetTitle(row) }}</el-button>
          </div>
        </section>
      </template>
      <template v-if="model.items.length">
        <h4>准备单里的问题</h4>
        <p class="hint">这些问题单独记录，不计入正式澄清。答复只供核对。</p>
        <section v-for="(item, index) in model.items" :key="index">
          <strong>{{ index + 1 }}. {{ sanitizeUserText(item.question) }}</strong>
          <p v-if="item.answer.trim()">已填答复　{{ item.answer }}</p>
          <small v-else class="hint">未填答复</small>
        </section>
      </template>
      <p v-if="model.history" class="hint">请核对文档和需求的当前版本。旧问题和答复未在这里展开。</p>
      <el-button v-if="model.hasSheet" link type="primary" :disabled="disabled" @click="emit('sheet')">
        {{ model.editable && model.items.length ? "去准备单填写答复" : "回看准备单" }}
      </el-button>
      <template v-if="model.notes.length">
        <h4>分析附注</h4>
        <p class="hint">分析时提出，尚未计入待办。</p>
        <ul><li v-for="note in model.notes" :key="note">{{ sanitizeUserText(note) }}</li></ul>
      </template>
    </div>
  </details>
</template>
<script setup lang="ts">
import { ref } from "vue";
import type { Clarification } from "@/api/requirements";
import { clarificationReasonText, sanitizeUserText } from "@/utils/labels";
import type { reviewQuestions } from "@/utils/reviewQuestions";

defineProps<{
  model: ReturnType<typeof reviewQuestions>;
  disabled: boolean;
  targetTitle: (row: Clarification) => string;
}>();
const emit = defineEmits<{
  resolve: [row: Clarification, status: "resolved" | "closed" | "open"];
  merge: [row: Clarification];
  sheet: [];
}>();
const panel = ref<HTMLDetailsElement>();
const heading = ref<HTMLElement>();
function reveal() {
  if (!panel.value) return;
  panel.value.open = true;
  heading.value?.focus({preventScroll:true});
  panel.value.scrollIntoView({block:"start"});
}
defineExpose({ reveal });

// 方案 60 §5.3：标签口径与工作台/工具栏筛选对齐（inconsistency=不一致；general=信息不足/待确认）
const clarificationKindMap: Record<string, { label: string; type: string }> = {
  inconsistency: { label: "不一致", type: "danger" },
  ambiguity: { label: "歧义", type: "warning" },
  infeasible: { label: "不可行", type: "danger" },
  incomplete: { label: "不完整", type: "warning" },
  duplicate: { label: "疑似重复", type: "info" },
  granularity: { label: "拆解粒度", type: "primary" },
  general: { label: "信息不足/待确认", type: "info" },
};

const clarificationStatusMap: Record<string, { label: string; type: string }> = {
  open: { label: "待处理", type: "warning" },
  resolved: { label: "已解决", type: "success" },
  closed: { label: "已忽略", type: "info" },
};

function clarificationLabel(kind: string): string {
  return clarificationKindMap[kind]?.label || kind || "信息不足/待确认";
}

function clarificationTagType(kind: string): string {
  return clarificationKindMap[kind]?.type || "info";
}

function clarificationStatusLabel(status: string): string {
  return clarificationStatusMap[status]?.label || status || "待处理";
}

function clarificationStatusTagType(status: string): string {
  return clarificationStatusMap[status]?.type || "info";
}
</script>

<style scoped>
.review-questions {
  border:1px solid var(--app-border); border-radius:8px; font-size:14px;
  margin:0 0 12px; overflow-wrap:anywhere; scroll-margin-top:10px;
}
.review-questions.pending { border-color:#ecd6aa; }
summary { display:block; list-style:none; background:#f5f8fc; padding:10px 12px; cursor:pointer; border-radius:8px; }
summary::-webkit-details-marker { display:none; }
.pending summary { background:#fff8e9; }
.pending .question-heading strong { color:#885016; }
.question-heading { display:flex; align-items:baseline; justify-content:space-between; gap:10px; }
.question-toggle { flex-shrink:0; color:var(--el-color-primary); font-size:13px; font-weight:600; }
.question-toggle::after { content:"展开 ▾"; }
[open] .question-toggle::after { content:"收起 ▴"; }
.preview {
  display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden;
  font-size:13px; line-height:1.55; margin-top:4px;
}
[open] .preview { display:none; }
.linked-questions { padding:0 12px 10px; }
.linked-questions h4 { margin:14px 0 4px; font-size:14px; }
section { padding:10px 0; border-top:1px solid var(--app-border); }
section strong, p, small { display:block; white-space:pre-wrap; margin:5px 0; }
.hint { font-size:13px; color:var(--app-text-secondary); }
.tags, .actions { display:flex; flex-wrap:wrap; gap:6px; }
.actions .el-button { margin:0 12px 0 0; min-height:28px; white-space:normal; text-align:left; }
ul { padding-inline-start:20px; }
@media(max-width:600px) {
  .actions .el-button { min-height:36px; }
  .question-heading { font-size:13px; }
}
</style>
