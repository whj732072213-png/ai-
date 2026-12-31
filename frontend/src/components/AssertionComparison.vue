<template>
  <div class="assertion-comparisons">
    <section v-for="item in diagnostics.items" :key="item.assertion" class="diagnostic-row">
      <div class="comparison-label">
        <span class="ordinal">断言 {{ item.assertion }}</span>
        <strong>{{ item.field }}{{ unitLabel(item.unit) }}</strong>
        <span class="reason">{{ diagnosticReason(item.reason) }}</span>
      </div>
      <p v-if="item.expected.state === 'hidden' && item.actual.state === 'hidden' && !item.expected.type && !item.actual.type" class="redaction">
        <LockKeyhole :size="14" aria-hidden="true" />预期与实际均已隐藏，仅显示比对结果。
      </p>
      <dl v-else class="comparison-values">
        <div>
          <dt>预期</dt>
          <dd>{{ operatorLabel(item.operator) }}{{ diagnosticValue(item.expected) }}</dd>
        </div>
        <div>
          <dt>实际</dt>
          <dd>{{ diagnosticValue(item.actual) }}</dd>
        </div>
        <div v-if="item.expected.state === 'visible' && item.actual.state === 'visible' && Number.isFinite(item.delta)" class="comparison-delta">
          <dt>差额</dt>
          <dd>{{ item.delta! > 0 ? '+' : '' }}{{ item.delta }}</dd>
        </div>
      </dl>
    </section>
    <p v-if="diagnostics.failed_total > diagnostics.items.length" class="muted">
      共 {{ diagnostics.failed_total }} 项失败断言，已记录前 {{ diagnostics.items.length }} 项。
    </p>
  </div>
</template>

<script setup lang="ts">
import { LockKeyhole } from "lucide-vue-next";
import type { AssertionDiagnosticValue, AssertionDiagnostics } from "@/api/executions";

defineProps<{ diagnostics: AssertionDiagnostics }>();

function operatorLabel(operator: string) {
  return operator === "not_in" ? "禁止命中 " : operator === "in" ? "允许命中 " : "";
}
function unitLabel(unit?: string) {
  return ({fen:"（分）", yuan:"（元）", count:"（次）", ms:"（毫秒）", s:"（秒）", percent:"（%）"} as Record<string,string>)[unit || ""] || "";
}
function diagnosticReason(reason: string) {
  return ({VALUE_MISMATCH:"值不一致", TYPE_MISMATCH:"类型不一致", PATH_MISSING:"字段缺失",
    NON_JSON:"不是合法 JSON", STATUS_MISMATCH:"HTTP 状态码不符合预期", CONTAINS_MISSING:"缺少预期内容",
    SCHEMA_MISMATCH:"结构校验失败", DETAIL_UNAVAILABLE:"详情不可用"} as Record<string,string>)[reason] || "无法核验详情";
}
function diagnosticValue(value: AssertionDiagnosticValue) {
  if (!value) return "未记录";
  if (value.state === "missing") return "响应缺少该字段";
  if (value.state === "null") return "null";
  if (value.state === "unavailable") return "无法取得";
  if (value.state !== "visible") {
    const type = ({string:"字符串", boolean:"布尔值", integer:"整数", number:"数值", object:"对象", array:"数组"} as Record<string,string>)[value.type || ""];
    return type ? "已隐藏（"+type+"）" : "已隐藏";
  }
  if (value.type === "string") return JSON.stringify(value.value);
  if (Array.isArray(value.value)) return value.value.join("、");
  return String(value.value);
}
</script>

<style scoped>
.diagnostic-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr);
  gap: 8px 20px;
  align-items: center;
  padding: 12px 0;
  overflow-wrap: anywhere;
  border-top: 1px solid var(--app-border);
}
.redaction { display: flex; align-items: center; gap: 7px; font-size: 13px; line-height: 1.55; color: var(--app-text-secondary); margin: 0; padding: 10px 12px; background: var(--app-fill); border-radius: var(--radius-sm); }
.redaction svg { flex-shrink: 0; }
.comparison-label { display: flex; align-items: baseline; gap: 4px 10px; flex-wrap: wrap; }
.comparison-label strong { font-weight: 600; }
.ordinal, .reason, dt { font-size: 12px; line-height: 18px; color: var(--app-text-secondary); }
.reason { margin-inline-start: auto; color: var(--app-danger-text); }
.comparison-values {
  display: grid;
  grid-auto-columns: minmax(0, 1fr);
  grid-auto-flow: column;
  background: var(--app-fill);
  border-radius: var(--radius-md);
  margin: 0;
  padding: 9px 0;
}
.comparison-values > div { padding: 0 12px; }
.comparison-values > div + div { border-left: 1px solid var(--app-border); }
dd { margin: 2px 0 0; font-size: 15px; line-height: 21px; font-variant-numeric: tabular-nums; font-weight: 600; }
.comparison-delta dd { color: var(--app-danger-text); }
@media (max-width: 760px) {
  .diagnostic-row { grid-template-columns: minmax(0, 1fr); }
  .comparison-values > div { padding: 0 10px; }
}
</style>
