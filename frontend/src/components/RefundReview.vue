<template>
  <el-button title="单笔授信全退，仅在本页核对" @click="visible = true">退款对账</el-button>
  <el-drawer v-model="visible" title="退款对账 · 授信全退" size="min(800px, 98vw)"
    destroy-on-close :close-on-click-modal="false" @close="clear">
    <div class="refund-review">
      <div class="intro">
        <p>每次核对一笔已全退的授信订单。只在本页计算，关闭即清空。请用脱敏代号。</p>
        <div class="actions">
          <el-button size="small" :disabled="editing" @click="demo(false)">拆分退款示例</el-button>
          <el-button size="small" :disabled="editing" @click="demo(true)">少退示例</el-button>
          <el-button v-if="editing || sample" link type="primary" @click="clear">清空重填</el-button>
        </div>
      </div>
      <section v-if="result" ref="verdict" role="status" tabindex="-1" class="verdict" :class="result.state">
        <strong>{{ sample ? '示例 · ' : '' }}{{ labels[result.state] }}</strong>
        <span v-if="result.groups.length">共 {{ result.groups.length }} 笔支付或退款</span>
        <ul v-if="result.issues.length">
          <li v-for="(issue, i) in result.issues.slice(0, expanded ? undefined : 5)" :key="i">{{ issue }}
            <button v-if="result.targets[i]" class="jump" @click="locate(result.targets[i])">定位{{ result.targets[i]?.field === 'ledger' ? '流水' : '支付' }}第 {{ result.targets[i]?.line }} 行</button>
          </li>
          <li v-if="result.issues.length > 5"><button class="jump" :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? '收起' : '展开其余 ' + (result.issues.length - 5) + ' 处' }}</button></li>
        </ul>
        <p v-else>支付与退款各等于订单总额，实收为零。各回执的扣减或回补金额均相符。</p>
        <table v-if="result.groups.length">
          <thead><tr><th>记录行</th><th>金额（元）</th><th>流水行</th><th>变动（元）</th><th>核对结果</th></tr></thead>
          <tbody>
            <tr v-for="g in result.groups" :key="g.line" :class="{ issue: g.problem }">
              <td><button class="jump" :aria-label="`支付记录第 ${g.line} 行`" @click="locate({field: 'payments', line: g.line})">{{ g.line }}</button></td>
              <td>{{ money(g.paid) }}</td>
              <td>
                <template v-if="!g.lines.length">—</template>
                <button v-for="line in g.lines" :key="line" class="jump" :aria-label="`授信流水第 ${line} 行`"
                  @click="locate({field: 'ledger', line})">{{ line }}</button>
              </td>
              <td>{{ g.lines.length ? money(g.credit) : '—' }}</td>
              <td>{{ g.problem || (g.lines.length > 1 ? '拆分合计相符' : '相符') }}</td>
            </tr>
          </tbody>
        </table>
      </section>
      <div class="fields">
        <label>订单代号<el-input v-model="form.order" placeholder="如 A" autocomplete="off" /></label>
        <label>订单总额（元）<el-input v-model="form.total" placeholder="如 100.00" autocomplete="off" /></label>
        <label>列表实收（元）<el-input v-model="form.received" placeholder="全退后应为 0" autocomplete="off" /></label>
      </div>
      <p>可带下方同名、同序表头。用制表符或逗号分列，金额单位为元。回执与流水用相同代号。</p>
      <div class="inputs">
        <label>支付记录 <small>支付为正，退款为负</small>
          <span>{{ paymentHeader.join('、') }}</span>
          <el-input ref="paymentsInput" wrap="off" v-model="form.payments" type="textarea" :rows="5" spellcheck="false"
            :placeholder="example(false).payments" />
        </label>
        <label>授信流水 <small>扣减为负，回补为正</small>
          <span>{{ ledgerHeader.join('、') }}</span>
          <el-input ref="ledgerInput" wrap="off" v-model="form.ledger" type="textarea" :rows="5" spellcheck="false"
            :placeholder="example(false).ledger" />
        </label>
      </div>
      <el-checkbox v-model="form.complete">已核实同一单位、同一笔全退授信订单，且两份明细均已取全</el-checkbox>
      <div class="actions">
        <el-button type="primary" @click="check">核对金额</el-button>
        <span>{{ sample ? '当前是合成示例，清空后可填自己的数据。' : '结果只核对所填明细，不证明账户余额或资金到账。' }}</span>
      </div>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import type { InputInstance } from "element-plus";
import { example, money, reconcile, ledgerHeader, paymentHeader, type LineTarget, type RefundInput } from "@/utils/refundCheck";

const labels = { matched: "金额相符", mismatch: "金额或记录不符", insufficient: "证据不足", review: "待复核" };
const blank = (): RefundInput => ({order: "", total: "", received: "", payments: "", ledger: "", complete: false});
const form = ref(blank());
const visible = ref(false);
const sample = ref(false);
const result = ref<ReturnType<typeof reconcile>>();
const verdict = ref<HTMLElement>();
const paymentsInput = ref<InputInstance>();
const ledgerInput = ref<InputInstance>();
const expanded = ref(false);
const editing = computed(() => !sample.value && Object.values(form.value).some(Boolean));

watch(form, () => { result.value = undefined; expanded.value = false; }, { deep: true, flush: "sync" });
watch(() => [form.value.order, form.value.total, form.value.received, form.value.payments, form.value.ledger],
  () => { form.value.complete = false; }, { flush: "sync" });

function locate(target: LineTarget | null) {
  if (!target) return;
  const area = (target.field === "payments" ? paymentsInput : ledgerInput).value?.textarea;
  if (!area) return;
  // DOM textarea values have normalized LF endings, including pasted CRLF input.
  const lines = area.value.split("\n");
  const index = target.line - 1;
  if (!lines[index]) return;
  const start = lines.slice(0, index).reduce((pos, line) => pos + line.length + 1, 0);
  area.focus({preventScroll: true});
  area.setSelectionRange(start, start + lines[index].length);
  area.scrollTop = index * parseFloat(getComputedStyle(area).lineHeight) - area.clientHeight / 3;
  area.scrollLeft = 0;
  area.scrollIntoView({block: "center"});
}

function clear() {
  form.value = blank();
  sample.value = false;
}
function demo(short: boolean) {
  form.value = example(short);
  form.value.complete = true;
  sample.value = true;
  check();
}
function check() {
  result.value = reconcile(form.value);
  nextTick(() => verdict.value?.focus());
}
</script>

<style scoped>
.refund-review { color: var(--el-text-color-primary); font-size: 14px; line-height: 1.55; display: grid; gap: 15px; grid-template-columns: minmax(0,1fr); }
.refund-review p { margin: 0; }
.refund-review p, .refund-review span, .refund-review small { color: var(--el-text-color-regular); font-size: 13px; font-weight: 400; }
.refund-review label:not(.el-checkbox) { display: grid; gap: 4px; font-weight: 600; min-width: 0; }
.inputs label { display: block; }
.inputs label span { display:block; margin: 4px 0; }
.intro, .inputs, .fields, .actions { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
.actions .el-button { margin-left: 0; }
.fields label { flex: 1 1 120px; }
.inputs label { flex: 1 1 300px; }
.refund-review :deep(.el-textarea__inner) { font: 13px/1.65 ui-monospace, monospace; }
.refund-review :deep(.el-checkbox) { height: auto; white-space: normal; }
.refund-review :deep(.el-checkbox__label) { line-height: 1.5; }
.verdict { padding: 14px; border: 1px solid var(--el-border-color); border-left: 4px solid var(--el-color-warning); border-radius: 8px; outline: none; }
.verdict.matched { border-left-color: var(--el-color-success); }
.verdict.mismatch { border-left-color: var(--el-color-danger); }
.verdict strong { font-size: 16px; margin-right: 12px; }
.verdict ul { margin: 4px 0; padding-left: 18px; }
.verdict table { margin-top: 10px; width: 100%; border-collapse: collapse; table-layout: fixed; font-size: 13px; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.verdict th, .verdict td { padding: 4px; text-align: right; border-top: 1px solid var(--el-border-color-lighter); }
.verdict th:first-child, .verdict td:first-child { width: 12%; text-align: left; }
.verdict th:last-child, .verdict td:last-child { width: 27%; }
.jump { background: transparent; border: 0; min-width: 24px; min-height: 24px; padding: 0 3px; color: var(--el-color-primary-dark-2); font: inherit; text-decoration: underline; text-underline-offset: 3px; cursor: pointer; }
.jump:hover, .jump:focus-visible { background: var(--el-color-primary-light-9); }
.verdict .issue { font-weight: 600; background: var(--el-color-warning-light-9); }
</style>
