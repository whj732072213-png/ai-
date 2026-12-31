import { onUnmounted, ref, watch, type Ref } from "vue";
import { ElMessage } from "element-plus";

/** [] is an absent filter. null is malformed: never drop it or round toward another asset. */
export function assetIds(raw: unknown, multiple = false): number[] | null {
  if (raw === undefined) return [];
  if (typeof raw !== "string") return null;
  const values = (multiple ? raw.split(",") : [raw]).map(v => v.trim());
  if (!values.every(v => /^\d+$/.test(v) && Number(v) > 0 && Number.isSafeInteger(Number(v)))) return null;
  return [...new Set(values.map(Number))];
}

/** Share one read per click/deep link. An old reply cannot replace a newer selection. */
export function useReviewDetail<T>(
  label: string,
  read: (id: number, options: Record<string, unknown>) => Promise<T>,
  getId: (data: T) => number,
  onMissing?: (id: number) => void,
  inScope?: (data: T) => boolean,
) {
  const detail = ref(null) as Ref<T | null>;
  const detailVisible = ref(false);
  const detailError = ref("");
  const detailLoading = ref(false);
  const detailId = ref(0);
  let sequence = 0;
  function invalidate() { ++sequence; detailLoading.value = false; }
  watch(detailVisible, visible => { if (!visible) invalidate(); }, {flush: "sync"});
  onUnmounted(invalidate);

  async function readDetail(id: number) {
    const current = ++sequence;
    detailId.value = id;
    detailLoading.value = true;
    detailError.value = "";
    detail.value = null;
    detailVisible.value = true;
    try {
      const data = await read(id, {silent: true});
      if (current !== sequence) return;
      if (!data || getId(data) !== id) {
        detailError.value = `${label}编号 ${id} 详情加载失败，返回的编号不一致，请重新核对。`;
        return;
      }
      if (inScope && !inScope(data)) {
        detailError.value = "这条记录不在所选项目或来源范围内。请核对项目、需求和测试点编号。";
        return;
      }
      detail.value = data;
      return data;
    } catch (error) {
      if (current !== sequence) return;
      const status = (error as {response?: {status?: number}})?.response?.status;
      if (status === 404) {
        detailVisible.value = false;
        ElMessage.warning(`${label}编号 ${id} 不存在或已删除，已显示${label}列表`);
        onMissing?.(id);
        return;
      }
      const reason = status ? `HTTP ${status}` : "连接中断或服务不可用";
      detailError.value = `${label}编号 ${id} 详情加载失败（${reason}）`;
    } finally {
      if (current === sequence) detailLoading.value = false;
    }
  }
  return {detail, detailVisible, detailError, detailId, detailLoading, readDetail};
}
