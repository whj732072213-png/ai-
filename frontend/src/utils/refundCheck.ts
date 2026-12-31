// One fully refunded credit order only. No storage, network, clocks or real identifiers.
export interface RefundInput {
  order: string;
  total: string;
  received: string;
  payments: string;
  ledger: string;
  complete: boolean;
}

interface Group {
  line: number;
  paid: number;
  lines: number[];
  credit: number;
  problem: string;
}

export const paymentHeader = ["订单", "回执", "类型", "金额", "渠道", "状态"];
export const ledgerHeader = ["订单", "流水", "操作", "金额", "扣款类型"];
export type LineTarget = {field: "payments" | "ledger"; line: number};
type Issue = {text: string; target?: LineTarget};

interface Check {
  state: "matched" | "insufficient" | "mismatch" | "review";
  issues: string[];
  targets: (LineTarget | null)[];
  groups: Group[];
}

export function example(short: boolean): RefundInput {
  return {
    order: "A", total: "100", received: "0", complete: true,
    payments: [
      "A,P1,支付,20,授信,成功",
      "A,P2,支付,80,授信,成功",
      "A,R1,退款,-20,授信,成功",
      "A,R2,退款,-80,授信,成功",
    ].join("\n"),
    ledger: [
      "A,P1,购买产品,-20,授信可用额度",
      "A,P2,购买产品,-80,授信可用额度",
      "A,R1,修改/取消订单,20,授信可用额度",
      "A,R2,修改/取消订单,50,授信可用额度",
      ...short ? [] : ["A,R2,修改/取消订单,30,授信可用额度"],
    ].join("\n"),
  };
}

// At most 500 rows of 11 digits in cents. Even sums of both sides fit safe integers.
function cents(raw: string): number | null {
  if (typeof raw !== "string") return null;
  const m = /^([+-]?)(\d{1,9})(?:\.(\d{1,2}))?$/.exec(raw.trim());
  if (!m) return null;
  return (m[1] === "-" ? -1 : 1) * (Number(m[2]) * 100 + Number((m[3] || "").padEnd(2, "0")));
}

export function money(amount: number) {
  const n = Math.abs(amount);
  return (amount < 0 ? "-" : "") + Math.floor(n / 100) + "." + String(n % 100).padStart(2, "0");
}

function validCode(key: string) {
  return /^[a-z0-9][a-z0-9_-]{0,63}$/i.test(key) && !/^(null|undefined|none|nan)$/i.test(key);
}

interface Row { line: number; amount: number; debit: boolean }
type Records = Map<string, Row[]>;
function readRows(raw: string, order: string, payment: boolean, rows: Records, errors: Issue[]) {
  const source = payment ? "支付记录" : "授信流水";
  if (!raw || raw.length > 128000) {
    errors.push({text: source + "不能为空或超过 128000 字符。"});
    return;
  }
  const lines = raw.split(/\r\n?|\n/);
  if (lines.length > 500) {
    errors.push({text: source + "超过 500 行，请核实是否只贴了一笔订单，勿截断明细。"});
    return;
  }
  const header = payment ? paymentHeader : ledgerHeader;
  const first = lines.findIndex(line => !!line.trim());
  const before = errors.length;
  lines.forEach((line, i) => {
    if (!line.trim()) return;
    const parts = line.split(line.includes("\t") ? "\t" : /[,，]/).map(s => s.trim());
    if (i === first && parts.length === header.length && parts.every((v, j) => v === header[j])) return;
    const [id, key, type, value, channel, status] = parts;
    const fail = (reason: string) => errors.push({
      text: `${source}第 ${i + 1} 行，${reason}。`, target: {field: payment ? "payments" : "ledger", line: i + 1},
    });
    if (parts.length !== header.length) return fail("列数不对，请按示例排列");
    if (id !== order) return fail("订单代号与上方不符，请排查串单");
    if (!validCode(key)) return fail("回执或流水代号无效，请用可区分的字母数字代号");
    if (payment && rows.has(key)) return fail("回执代号重复，请核实是否重复粘贴或代号冲突");
    if (channel !== (payment ? "授信" : "授信可用额度")) return fail("请核实授信类型，混合支付暂不支持");
    if (payment && status !== "成功") return fail("状态不是成功，请先确认最终结果");
    const debit = type === (payment ? "支付" : "购买产品");
    if (!debit && type !== (payment ? "退款" : "修改/取消订单")) return fail("业务类型不在本次核对范围");
    const amount = cents(value);
    if (!amount) return fail("金额需非零，整数最多 9 位，小数最多 2 位");
    const group = rows.get(key) ?? [];
    group.push({ line: i + 1, amount, debit });
    rows.set(key, group);
  });
  if (!rows.size && errors.length === before) errors.push({text: source + "缺少有效明细。"});
}

export function reconcile(input: RefundInput): Check {
  const issues: Issue[] = [];
  const groups: Group[] = [];
  function result(state: Check["state"]): Check {
    return {state, groups, issues: issues.map(i => i.text), targets: issues.map(i => i.target ?? null)};
  }
  const order = input.order.trim();
  const total = cents(input.total);
  const received = cents(input.received);
  if (!validCode(order)) issues.push({text: "订单代号请用 1 至 64 位字母、数字、短横线或下划线，以字母或数字开头。"});
  if (total === null || total <= 0 || received === null)
    issues.push({text: "请填写正的订单总额和列表实收，整数最多 9 位，小数最多 2 位。"});
  const payments: Records = new Map();
  const ledger: Records = new Map();
  readRows(input.payments, order, true, payments, issues);
  readRows(input.ledger, order, false, ledger, issues);
  if (input.complete !== true) issues.push({text: "请先确认订单范围和两份明细的完整性。"});
  if (issues.length || total === null || received === null) return result("insufficient");

  const review: Issue[] = [];
  let charged = 0, refunded = 0;
  for (const [key, [entry]] of payments) {
    const entries = ledger.get(key) ?? [];
    const credit = entries.reduce((sum, row) => sum + row.amount, 0);
    const debit = entry.debit;
    const paid = entry.amount;
    if (debit) charged += paid;
    else refunded -= paid;
    const difference = Math.abs(credit) - Math.abs(paid);
    let problem = "";
    const invalid = entries.find(row => row.debit !== debit || (row.amount < 0) !== debit);
    if ((paid > 0) !== debit) problem = "支付应为正，退款应为负";
    else if (!entries.length) problem = "找不到对应流水，请核对代号和漏记情况";
    else if (invalid) problem = `流水第 ${invalid.line} 行类型或金额方向不符`;
    else if (difference) problem = (difference > 0 ? "多" : "少") + (debit ? "扣减 " : "回补 ") + money(Math.abs(difference)) + " 元";
    if (problem) issues.push({
      text: `支付记录第 ${entry.line} 行，${problem}。`,
      target: invalid && (paid > 0) === debit ? {field: "ledger", line: invalid.line} : {field: "payments", line: entry.line},
    });
    else if (new Set(entries.map(row => row.amount)).size < entries.length) {
      problem = "同额拆分，需查明细编号";
      review.push({text: `支付记录第 ${entry.line} 行有同额流水，请凭明细编号区分拆分和重复入账。`,
      target: {field: "payments", line: entry.line}});
    }
    groups.push({line: entry.line, paid, lines: entries.map(row => row.line), credit, problem});
  }
  for (const [key, rows] of ledger) {
    if (!payments.has(key)) issues.push({text: `流水第 ${rows[0].line} 行找不到支付记录，请检查遗漏或代号。`,
      target: {field: "ledger", line: rows[0].line}});
  }
  if (charged !== total || refunded !== total)
    issues.push({text: `支付合计 ${money(charged)} 元，退款合计 ${money(refunded)} 元，应各等于订单总额 ${money(total)} 元。`});
  if (received !== 0 || charged - refunded !== received)
    issues.push({text: `列表实收 ${money(received)} 元，记录净额 ${money(charged - refunded)} 元，全退后两者应均为零。`});
  const state = issues.length ? "mismatch" : review.length ? "review" : "matched";
  issues.push(...review);
  return result(state);
}
