import { onUnmounted, ref } from "vue";
import { listProjects, type Project } from "@/api/projects";

/** Failure never means an empty project list. Resolve the URL only after a successful read. */
export function useProjectList() {
  const projectLoadFailed = ref(false);
  const projectListPending = ref(false);
  let disposed = false;
  onUnmounted(() => { disposed = true; });

  async function readProjects() {
    if (projectListPending.value || disposed) return;
    projectListPending.value = true;
    projectLoadFailed.value = false;
    try {
      // Never turn a truncated list into "project missing" and broaden the filter.
      const projects: Project[] = [];
      const seen = new Set<number>();
      let total: number | undefined;
      let size = 500;
      for (let number = 1; !disposed; number++) {
        const page = await listProjects({ page: number, size }, { silent: true });
        if (disposed) return;
        if (!Array.isArray(page?.items) || !Number.isSafeInteger(page.total) || page.total < 0
          || (total !== undefined && page.total !== total)
          || (page.page ?? 1) !== number) throw new Error("项目分页不一致");
        total = page.total;
        // Older single-page responses can omit size and page.
        const reportedSize = page.size ?? size;
        if (!Number.isSafeInteger(reportedSize) || reportedSize < 1 || reportedSize > size
          || (number > 1 && reportedSize !== size)
          || page.items.length !== Math.min(reportedSize, total - projects.length)) {
          throw new Error("项目列表不完整");
        }
        size = reportedSize;
        for (const item of page.items) {
          if (!Number.isSafeInteger(item?.id) || item.id <= 0 || seen.has(item.id)
            || typeof item.name !== "string" || !item.name.trim()) throw new Error("项目重复或无效");
          seen.add(item.id);
          projects.push(item);
        }
        if (projects.length === total) return projects;
      }
    } catch {
      if (!disposed) projectLoadFailed.value = true;
    } finally {
      if (!disposed) projectListPending.value = false;
    }
  }
  return { projectLoadFailed, projectListPending, readProjects };
}
