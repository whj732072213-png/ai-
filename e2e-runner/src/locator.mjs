import { E2EError } from "./schema.mjs";

// T1.2（docs/plans/49 1a）：Scope 作用域类型与 Match 匹配策略（与 schema.mjs/validation.py 双端同步）。
export const SCOPE_TYPES = new Set(["modal", "row", "card", "container"]);
export const MATCH_VALUES = new Set(["unique", "first", "last", "nth"]);
// match 只允许常规操作类动作；scope 额外允许 check_all_visible（批量勾选限定容器）
export const SCOPE_MATCH_ACTIONS = new Set(["click", "fill", "select_option", "check", "uncheck", "hover"]);
export const SCOPE_ACTIONS = new Set([...SCOPE_MATCH_ACTIONS, "check_all_visible"]);

export function resolveLocator(page, target) {
  switch (target.type) {
    case "role":
      return page.getByRole(target.role, options(target, "name"));
    case "label":
      return page.getByLabel(target.name, options(target));
    case "placeholder":
      return page.getByPlaceholder(target.name, options(target));
    case "text":
      return page.getByText(target.name, options(target));
    case "test_id":
      return page.getByTestId(target.value);
    case "css":
      return page.locator(target.name);
    case "xpath": {
      // 用户可能写 //div[@id='x'] 或 xpath=//div[@id='x']，统一成 Playwright xpath 语法
      const expr = String(target.name || "").trim();
      return page.locator(expr.startsWith("xpath=") ? expr : `xpath=${expr}`);
    }
    default:
      throw new E2EError("E2E_001", `定位器类型不支持: ${target.type}`);
  }
}

function options(target, key) {
  const result = {};
  if (key && target[key] !== undefined) result[key] = target[key];
  if (target.exact !== undefined) result.exact = target.exact;
  return result;
}

export async function requireUnique(locator, action) {
  // 操作步骤：等待元素出现（SPA 渲染时序——navigate 完成 ≠ Vue 挂载完成）再判唯一性。
  // 注意：多匹配 locator 的 waitFor 本身会 strict 失败，因此等待用 first()；
  // 等待超时 → 找不到元素 → E2E_001；多个匹配 → E2E_002（不盲目点第一个）。
  try {
    await locator.first().waitFor({ state: "attached" });
  } catch {
    throw new E2EError("E2E_001", "没有找到匹配元素（等待超时）", { action });
  }
  const count = await locator.count();
  if (count === 0) throw new E2EError("E2E_001", "没有找到匹配元素", { action });
  if (count !== 1) throw new E2EError("E2E_002", `定位器匹配到 ${count} 个元素`, { action, count });
}

/**
 * T1.2 作用域容器解析：先容器后目标（Playwright 链式定位，评审 P1-1：容器自身必须唯一）。
 * - modal：包含 scope.locator 标志的 dialog（弹窗内/外同名按钮区分）
 * - row：包含标志的表格行/列表行（tr/li）
 * - card/container：scope.locator 直接定位容器元素自身（如卡片 aria-label / css）
 */
export async function resolveScopeContainer(page, scope) {
  const flag = resolveLocator(page, scope.locator);
  let container;
  if (scope.type === "modal") container = page.getByRole("dialog").filter({ has: flag });
  else if (scope.type === "row") container = page.locator("tr, li").filter({ has: flag });
  else container = flag;
  try {
    await container.first().waitFor({ state: "attached" });
  } catch {
    throw new E2EError("E2E_001", `作用域容器未找到（${scope.type}）`, { action: "scope", category: "scope_not_found" });
  }
  const count = await container.count();
  if (count === 0) {
    throw new E2EError("E2E_001", `作用域容器未找到（${scope.type}）`, { action: "scope", category: "scope_not_found" });
  }
  if (count !== 1) {
    throw new E2EError("E2E_002", `作用域容器匹配到 ${count} 个（容器必须唯一）`, { action: "scope", count, category: "scope_ambiguous" });
  }
  return container;
}

/**
 * T1.2 操作动作目标解析：scope（先容器后目标）+ match 策略。
 * - unique（默认）：返回原 locator，由 requireUnique 保留 E2E_001/E2E_002 语义；
 * - first/last/nth：显式声明；nth 越界 → E2E_021（索引从 0 起，负值已在校验层拒绝）。
 */
export async function resolveActionLocator(page, step) {
  let base = resolveLocator(page, step.target);
  if (step.scope) {
    const container = await resolveScopeContainer(page, step.scope);
    base = container.locator(resolveLocator(page, step.target));
  }
  const match = step.match ?? "unique";
  if (match === "unique") return { locator: base, requireUnique: true };
  try {
    await base.first().waitFor({ state: "attached" });
  } catch {
    throw new E2EError("E2E_001", "没有找到匹配元素（等待超时）", { action: step.action });
  }
  const count = await base.count();
  if (count === 0) throw new E2EError("E2E_001", "没有找到匹配元素", { action: step.action });
  if (match === "first") return { locator: base.first(), requireUnique: false };
  if (match === "last") return { locator: base.last(), requireUnique: false };
  if (count <= step.index) {
    throw new E2EError("E2E_021", `定位器索引越界：共 ${count} 个匹配，index=${step.index}`, {
      action: step.action,
      count,
      index: step.index,
      category: "index_out_of_range",
    });
  }
  return { locator: base.nth(step.index), requireUnique: false };
}
