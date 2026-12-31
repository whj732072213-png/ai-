/**
 * 列表页项目范围解析（docs/plans/51）。
 *
 * 冻结语义（docs/08 §6）：`0=全部项目`、`-1=未归属`（仅本来支持未归属的页面）、`正整数=指定项目`。
 * 本轮四个列表（需求/测试点/用例/Web UI 场景）在 URL 没有 project_id 时默认「全部项目」，
 * 不再默认第一个项目。测试设计页遇到 invalid 时暂停读取，由用户主动清除无效范围。
 * 请求层约定：全部项目时**不传** project_id，绝不把 0 当实体项目发给后端。
 */
export const PROJECT_ALL = 0;
export const PROJECT_UNASSIGNED = -1;

export interface ProjectLike {
  id: number;
  name: string;
}

export interface ProjectScopeResolution {
  /** 最终生效的项目范围值（0=全部、-1=未归属、正整数=项目） */
  value: number;
  /** URL 中的 project_id 无效（不存在/格式错误/页面不支持未归属）。value 仅为候选范围。 */
  invalid: boolean;
  /** URL 是否显式携带了 project_id */
  explicit: boolean;
}

export interface ResolveProjectScopeOptions {
  /** 页面是否支持「未归属」（-1）语义；默认 false，-1 视为无效并回退 */
  allowUnassigned?: boolean;
  /** 无 URL 参数时的默认范围：all=全部项目（本轮四列表）；first=第一个项目（历史行为，供兼容） */
  defaultScope?: "all" | "first";
}

function firstProjectId(projects: ProjectLike[]): number {
  return projects[0]?.id ?? PROJECT_ALL;
}

/** 解析项目范围；不做网络请求，纯函数便于回归验证。 */
export function resolveProjectScope(
  raw: unknown,
  projects: ProjectLike[],
  options: ResolveProjectScopeOptions = {},
): ProjectScopeResolution {
  const fallback = options.defaultScope === "first" ? firstProjectId(projects) : PROJECT_ALL;
  if (raw === undefined || raw === null || raw === "") {
    return { value: fallback, invalid: false, explicit: false };
  }
  const text = Array.isArray(raw) ? String(raw[0]) : String(raw);
  const value = Number(text);
  if (!Number.isInteger(value)) {
    return { value: fallback, invalid: true, explicit: true };
  }
  if (value === PROJECT_ALL) {
    return { value, invalid: false, explicit: true };
  }
  if (value === PROJECT_UNASSIGNED) {
    return options.allowUnassigned
      ? { value, invalid: false, explicit: true }
      : { value: fallback, invalid: true, explicit: true };
  }
  if (projects.some((item) => item.id === value)) {
    return { value, invalid: false, explicit: true };
  }
  // 深链指向已删除/不存在的项目：安全回退到默认范围（全部项目），不得落到第一个项目
  return { value: fallback, invalid: true, explicit: true };
}

/** 项目名展示：全部/未归属有固定文案；找不到项目（已归档/超出一页）回退为「项目 #N」，不伪造名称。 */
export function projectNameOf(projectId: number | null | undefined, projects: ProjectLike[]): string {
  if (projectId === null || projectId === undefined) return "未归属";
  if (projectId === PROJECT_ALL) return "全部项目";
  if (projectId === PROJECT_UNASSIGNED) return "未归属";
  const found = projects.find((item) => item.id === projectId);
  return found ? found.name : `项目 #${projectId}`;
}

export function isAllProjects(value: number | null | undefined): boolean {
  return value === null || value === undefined || value === PROJECT_ALL;
}

/** 两个 query 对象是否等价（值统一按字符串比较，供「状态→URL」避免无意义 replace）。 */
export function queryEquals(current: Record<string, unknown>, next: Record<string, string>): boolean {
  const normalize = (value: unknown): string => {
    if (value === undefined || value === null) return "";
    return Array.isArray(value) ? value.join(",") : String(value);
  };
  const keys = new Set([...Object.keys(current), ...Object.keys(next)]);
  for (const key of keys) {
    if (normalize(current[key]) !== normalize(next[key])) return false;
  }
  return true;
}

/**
 * 生成「保留其他 query 参数」的新 query：patch 中值为 null 表示删除该参数。
 * 深链场景必须保留与本次筛选无关的参数（如场景页的 create=1 / requirement_id）。
 */
export function patchQuery(
  current: Record<string, unknown>,
  patch: Record<string, string | null | undefined>,
): Record<string, string> {
  const next: Record<string, string> = {};
  for (const [key, value] of Object.entries(current)) {
    if (Array.isArray(value)) next[key] = value.map((item) => String(item)).join(",");
    else if (value !== undefined && value !== null) next[key] = String(value);
  }
  for (const [key, value] of Object.entries(patch)) {
    if (value === null || value === undefined || value === "") delete next[key];
    else next[key] = String(value);
  }
  return next;
}
