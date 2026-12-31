import { computed, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { assetIds } from "./useReviewDetail";
import { invalidDesignQuery, scopedIds } from "@/utils/designFlow";

/** Shared source filters. A project change clears every dependent filter together.
 * URL errors are distinct from an absent filter; the view must not fetch or export on error. */
export function useDesignFilters(cases = false) {
  const route = useRoute();
  const cleared = ref(false);
  const doc = computed(() => assetIds(route.query.design_doc));
  const api = computed(() => assetIds(route.query.api_document_id));
  const points = computed(() => scopedIds(cases ? route.query.test_point_ids : route.query.design_points));
  const requirements = computed(() => cases ? scopedIds(route.query.requirement_ids) : []);
  const badScope = computed(() => invalidDesignQuery(route.query) || !doc.value || !api.value || !points.value || !requirements.value ||
    !!(doc.value.length && api.value.length) ||
    (cases && (!!points.value.length && route.query.test_point_id !== undefined ||
      !!requirements.value.length && route.query.requirement_id !== undefined)));
  const apiDocument = computed(() => cleared.value ? undefined : api.value?.[0]);
  const designDocument = computed(() => cleared.value ? undefined : doc.value?.[0]);
  const scopedPoints = computed(() => cleared.value ? [] : points.value || []);
  const scopedRequirements = computed(() => cleared.value ? [] : requirements.value || []);
  const sourceKey = computed(() => [apiDocument.value, designDocument.value,
    scopedRequirements.value.join(","), scopedPoints.value.join(",")].join("/"));
  const sourceParams = computed(() => ({
    api_document_id: apiDocument.value,
    requirement_document_id: designDocument.value,
    ...(cases ? {
      test_point_ids: scopedPoints.value.join(",") || undefined,
      requirement_ids: scopedRequirements.value.join(",") || undefined,
    } : { ids: scopedPoints.value.join(",") || undefined }),
  }));
  function clearSources() { cleared.value = true; }
  function sourcePatch(): Record<string, string | null> {
    if (!cleared.value) return {};
    return { api_document_id:null, design_doc:null,
      ...(cases ? {test_point_ids:null,requirement_ids:null} : {design_points:null,design_type:null}) };
  }
  watch(() => route.query, () => { cleared.value = false; });
  return { apiDocument, designDocument, scopedPoints, scopedRequirements, badScope,
    sourceKey, sourceParams, clearSources, sourcePatch };
}
