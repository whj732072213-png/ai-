import { onBeforeUnmount, ref, shallowRef, watch, type Ref } from "vue";

type Filters = Record<string, unknown>;
type Read<T> = (params: Filters, config?: Filters) => Promise<{ items: T[]; total: number }>;

/** 输入期间立即停用旧选项。切换范围、翻页或关闭时撤销旧请求，不用过期结果替换新内容。 */
export function useChoicePage<T>(
  read: Read<T>, filter: Ref<Filters | null>, size = 12,
) {
  const keyword = ref("");
  const page = ref(1);
  const rows = shallowRef<T[]>([]);
  const total = ref(0);
  const busy = ref(false);
  const error = ref(false);
  let task: AbortController | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;

  function cancel() {
    clearTimeout(timer);
    task?.abort();
  }

  function load(next = 1, debounce = false) {
    cancel();
    const scope = filter.value;
    page.value = next;
    rows.value = [];
    error.value = false;
    busy.value = scope !== null;
    if (next === 1 || !scope) total.value = 0;
    if (!scope) return;
    const term = keyword.value.trim();
    const job = new AbortController();
    task = job;
    async function fetchPage() {
      try {
        const result = await read({ ...scope, keyword: term || undefined, page: next, size },
          { signal: job.signal, silent: true });
        if (job.signal.aborted) return;
        if (!result.items.length && result.total && next > 1) {
          load(Math.min(next - 1, Math.ceil(result.total / size)));
          return;
        }
        rows.value = result.items;
        total.value = result.total;
      } catch {
        if (!job.signal.aborted) error.value = true;
      } finally {
        if (!job.signal.aborted) busy.value = false;
      }
    }
    if (debounce && term) timer = setTimeout(fetchPage, 220);
    else void fetchPage();
  }

  watch(filter, () => load(), { immediate: true, flush: "sync" });
  watch(keyword, () => load(1, true), { flush: "sync" });
  onBeforeUnmount(cancel);
  return { rows, total, keyword, page, busy, error, size, load };
}
