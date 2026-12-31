import { onUnmounted, ref } from "vue";

/** Switch dense tables and detail fields together, also on resize and device rotation. */
export function useNarrowLayout(maxWidth = 760) {
  const query = window.matchMedia(`(max-width: ${maxWidth}px)`);
  const narrow = ref(query.matches);
  const update = () => { narrow.value = query.matches; };
  query.addEventListener("change", update);
  onUnmounted(() => query.removeEventListener("change", update));
  return narrow;
}
