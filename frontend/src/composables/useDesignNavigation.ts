import { inject, provide, shallowRef, watchEffect, type InjectionKey, type ShallowRef } from "vue";
import { designPath, stages, type DesignScope, type Stage } from "@/utils/designFlow";

type CurrentPage = { stage: Stage; scope: DesignScope };
const currentPage: InjectionKey<ShallowRef<CurrentPage | undefined>> = Symbol("design-navigation");

/** Only this layout's mounted design page can supply context. Never replay a detail or action query. */
export function provideDesignNavigation() {
  const active = shallowRef<CurrentPage>();
  provide(currentPage, active);
  return (path: string, from: string) => {
    const page = active.value;
    if (!page || from !== "/" + page.stage || path === from) return;
    const target = stages.find(([key]) => path === "/" + key)?.[0];
    if (!target) return;
    // An API document has no PRD analysis step. Its project is still a valid menu destination.
    return designPath(target, page.scope) ?? designPath(target, { project: page.scope.project })
      ?? { path, query: { project_id: String(page.scope.project) } };
  };
}

export function useDesignNavigation(props: CurrentPage & { disabled?: boolean }) {
  const active = inject(currentPage, null);
  if (!active) return;
  watchEffect((cleanup) => {
    if (props.disabled) return;
    const page = { stage: props.stage, scope: props.scope };
    active.value = page;
    cleanup(() => { if (active.value === page) active.value = undefined; });
  });
}
