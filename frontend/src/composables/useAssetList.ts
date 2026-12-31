import { onBeforeUnmount, ref, shallowRef, type Ref } from "vue";

type Params = Record<string, unknown>;

/** 项目范围解析完才读列表。每次翻页、搜索、刷新都由最近一次操作决定显示结果。 */
export function useAssetList<T>(
  project: Ref<number | null>,
  read: (params: Params, config: Params) => Promise<{ items: T[]; total: number }>,
  filters: () => Params = () => ({}),
) {
  const keyword = ref("");
  const applied = ref("");
  const page = ref(1);
  const size = 20;
  const total = ref(0);
  const loading = ref(false);
  const listError = ref(false);
  const items = shallowRef<T[]>([]);
  let task: AbortController | undefined;

  function clearRows() {
    items.value = [];
    total.value = 0;
  }

  async function load(): Promise<boolean> {
    task?.abort();
    listError.value = false;
    const pid = project.value;
    if (pid === null) {
      loading.value = false;
      clearRows();
      return false;
    }
    const next = keyword.value.trim();
    if (applied.value !== next) page.value = 1;
    applied.value = next;
    const request = new AbortController();
    task = request;
    loading.value = true;
    try {
      const result = await read({
        ...filters(), project_id: pid === 0 ? undefined : pid, keyword: next || undefined,
        page: page.value, size,
      }, { signal: request.signal, silent: true });
      if (request.signal.aborted) return false;
      const last = Math.max(1, Math.ceil(result.total / size));
      if (!result.items.length && page.value > last) {
        page.value = last;
        return load();
      }
      items.value = result.items;
      total.value = result.total;
      return true;
    } catch {
      if (!request.signal.aborted) {
        clearRows();
        listError.value = true;
      }
      return false;
    } finally {
      if (request === task) loading.value = false;
    }
  }
  function search() {
    page.value = 1;
    return load();
  }
  function clearSearch() {
    keyword.value = "";
    return search();
  }
  function changePage(value: number) {
    page.value = value;
    return load();
  }
  function changeScope() {
    clearRows();
    return search();
  }
  onBeforeUnmount(() => task?.abort());
  return { keyword, applied, page, size, total, loading, listError, items, load, search, clearSearch, changePage, changeScope };
}
