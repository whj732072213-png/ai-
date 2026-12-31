import type { Router, RouteLocationRaw } from "vue-router";
import { nextTick } from "vue";

export type DesignResult = {
  summary:string;
  notice?:string;
  detail?:string;
};

// A short-lived handoff for the landing page. No source text in the URL, history or storage.
let result: { target:string; data:DesignResult } | undefined;
export async function showDesignResult(router:Router, to:RouteLocationRaw, data:DesignResult) {
  const delivery = {target:router.resolve(to).fullPath, data};
  result=delivery;
  try {
    await router.push(to);
    await nextTick();
  } finally {
    if (result===delivery) result=undefined;
  }
}
export function takeDesignResult(fullPath:string) {
  const data=result?.target===fullPath ? result.data : undefined;
  result=undefined;
  return data;
}
