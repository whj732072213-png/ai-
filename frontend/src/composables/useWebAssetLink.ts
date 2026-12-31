import { onBeforeUnmount, ref, watch, type Ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { webId } from "@/utils/webSuite";

type Asset = { id: number; project_id: number | null };
type Config = { params: { project_id?: number }; silent: boolean; signal: AbortSignal };

export function matchesAsset(item: Asset, id: number, scope: number) {
  return item.id === id && (scope === 0 || (item.project_id ?? -1) === scope);
}

/** 按链接指定的项目读取原对象。临时故障保留链接，失效或跨项目的链接不进入编辑器。 */
export function useWebAssetLink<T>(options: {
  project: Ref<number | null>;
  key: "scenario_id" | "environment_id" | "suite_id";
  label: string;
  related?: string[];
  read: (id: number, scope: number, config: Config) => Promise<T | undefined>;
  open: (value: T) => void;
  close: () => void;
}) {
  const route = useRoute(), router = useRouter();
  const {project, key, related = []} = options;
  const linkError = ref("");
  const canRetryLink = ref(false);
  const linkLoading = ref(false);
  let task: AbortController | undefined;

  function cancelLink() {
    task?.abort();
    linkLoading.value = false;
    canRetryLink.value = false;
  }
  function clearLink() {
    cancelLink();
    if (route.query[key] === undefined) return;
    const query = {...route.query};
    for (const field of [key, ...related]) delete query[field];
    if (key === "scenario_id") {
      for (const field of ["check_env", "check_mode", "check_browser", "check_stop"]) delete query[field];
    }
    void router.replace({query});
  }
  function rejectLink() {
    linkError.value = key === "scenario_id" && route.query.review_suite !== undefined
      ? "套件或场景已变化，请回到套件检查最新范围。"
      : "当前范围内找不到指定的" + options.label + "，请检查项目、编号或删除状态。";
    clearLink();
    options.close();
  }

  async function openLink() {
    cancelLink();
    const raw = route.query[key];
    const scope = project.value;
    if (scope === null || raw === undefined) return;
    linkError.value = "";
    const id = webId(raw);
    if (!id || (route.query.project_id !== undefined && route.query.project_id !== String(scope))) {
      rejectLink();
      return;
    }
    const request = new AbortController();
    task = request;
    linkLoading.value = true;
    try {
      const item = await options.read(id, scope, {
        params: {project_id:scope || undefined}, silent:true, signal:request.signal,
      });
      if (request.signal.aborted || project.value !== scope || route.query[key] !== raw) return;
      if (item) options.open(item);
      else rejectLink();
    } catch (error) {
      if (request.signal.aborted) return;
      const status = (error as {response?:{status?:number}})?.response?.status;
      if (status === 404 || status === 422) rejectLink();
      else {
        linkError.value = options.label + "详情暂时无法读取，链接已保留。";
        canRetryLink.value = true;
        options.close();
      }
    } finally {
      if (task === request) linkLoading.value = false;
    }
  }
  watch([project, () => route.query[key], ...related.map(field => () => route.query[field])], (values, previous) => {
    cancelLink();
    if (values[0] !== previous[0]) linkError.value = "";
    if (route.query[key] !== undefined) void openLink();
    else if (previous[1] !== undefined || previous[0] != null && previous[0] !== values[0]) options.close();
  });
  onBeforeUnmount(cancelLink);
  return { linkLoading, linkError, canRetryLink, openLink, clearLink, cancelLink };
}
