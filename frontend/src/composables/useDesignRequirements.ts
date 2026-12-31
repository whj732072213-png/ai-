import { computed, shallowRef, watch, type Ref } from "vue";
import type { listRequirements, Requirement } from "@/api/requirements";

const optionLimit = 500;

/** A missing title or late review hint must never change the selected filters. */
export function useDesignRequirements(
  project: Ref<number | null>, document: Ref<number | undefined>, invalid: Ref<boolean>,
  selected: () => number[], read: typeof listRequirements, pageIds: () => number[] = () => [],
) {
  const scope = computed(() => invalid.value || project.value === null || project.value === -1 ? null : {
    project_id: project.value || undefined, document_id: document.value,
  });
  const first = shallowRef<Requirement[]>();
  const extra = shallowRef<Requirement[]>([]);
  const filling = shallowRef(false);
  const picked = computed(() => selected().join(","));
  const blocked = computed(pageIds);
  // For a single source the existing selected-ID lookup already fills the gap.
  const requested = computed(() => picked.value ? selected() : blocked.value);
  function matches(row: Requirement) {
    const target = scope.value;
    return target && (!target.project_id || (row.project_id ?? -1) === target.project_id)
      && (!target.document_id || row.document_id === target.document_id);
  }
  watch(scope, async (target, _, onCleanup) => {
    let current = true;
    onCleanup(() => { current = false; });
    first.value = undefined;
    // In all projects the view offers no dropdown. Fetch only the selected IDs.
    if (!target?.project_id) { first.value = []; return; }
    try {
      const page = await read({ ...target, page:1, size:optionLimit });
      if (current) first.value = page.items.filter(matches);
    } catch {
      if (current) first.value = [];
    }
  }, { immediate:true });

  watch([scope, first, requested, picked], async ([target, options, ids, selection], _, onCleanup) => {
    let current = true;
    onCleanup(() => { current = false; });
    extra.value = [];
    filling.value = false;
    if (!target || !options || !ids.length) return;
    if (!selection && (!target.project_id || options.length < optionLimit)) return;
    const missing = new Set(ids);
    for (const row of options) missing.delete(row.id);
    if (!missing.size) return;
    filling.value = true;
    try {
      const page = await read({ ...target, ids:[...missing].join(","), page:1, size:missing.size },
        selection ? undefined : {silent:true,timeout:3000});
      if (current) extra.value = page.items.filter(row => missing.has(row.id) && matches(row));
    } catch {
      // Keep the selected ID and the ordinary row/next-page actions available.
    } finally {
      if (current) filling.value = false;
    }
  }, { immediate:true });
  const sources = computed(() => [...(first.value || []), ...extra.value]);
  // Add only explicit selections to the picker. Page hints are navigation, not filters.
  const options = computed(() => picked.value ? sources.value : first.value || []);
  const checking = computed(() => !!blocked.value.length && (!first.value || filling.value));
  return { options, sources, checking };
}
