import { computed, onMounted, onUnmounted, ref, watch, type Ref } from "vue";
import { onBeforeRouteLeave, onBeforeRouteUpdate } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { isReviewConflict } from "./useReviewRecovery";

/** Protect the editor shown on screen. Do not persist draft contents to browser storage. */
export function useDesignDraft(
  visible: Ref<boolean>, key: "requirement_id"|"testpoint_id"|"case_id",
  value: () => unknown, saving: Ref<boolean>, extraChanged: () => boolean = () => false,
) {
  const saved = ref("");
  const saveConflict = ref(false);
  function saveFailed(error: unknown) {
    if (visible.value && isReviewConflict(error)) saveConflict.value = true;
  }
  // readDetail opens the drawer before its request resolves. Never compare a new
  // object with the form left behind by a successful save or an explicit discard.
  watch(visible, open => {
    if (!open) { saved.value = ""; saveConflict.value = false; }
  }, { flush: "sync" });
  const remember = () => { saved.value = JSON.stringify(value()); saveConflict.value = false; };
  const dirty = computed(() => visible.value && !!saved.value &&
    (extraChanged() || saved.value !== JSON.stringify(value())));

  async function canDiscard() {
    if (!visible.value) return true;
    if (saving.value) {
      ElMessage.info("正在保存，请稍候。");
      return false;
    }
    if (!dirty.value) return true;
    return ElMessageBox.confirm("这些修改还没有保存。放弃后将保留上次保存的内容。","放弃未保存的修改？", {
      confirmButtonText:"放弃修改", cancelButtonText:"继续编辑", type:"warning",
    }).then(()=>true,()=>false);
  }
  async function beforeClose(done: () => void) {
    if (await canDiscard()) done();
  }
  onBeforeRouteLeave(canDiscard);
  onBeforeRouteUpdate((to,from) => {
    const scopeKeys = [key, "project_id", "design_doc", "api_document_id", "document_id",
      "requirement_id", "requirement_ids", "test_point_ids", "test_point_id", "design_points", "design_req", "case_type"];
    if (scopeKeys.some(name => to.query[name] !== from.query[name])) return canDiscard();
    return true;
  });
  function warn(event: BeforeUnloadEvent) {
    if (dirty.value || saving.value) {
      event.preventDefault();
      event.returnValue = true;
    }
  }
  onMounted(()=>window.addEventListener("beforeunload",warn));
  onUnmounted(()=>window.removeEventListener("beforeunload",warn));
  return {dirty,remember,canDiscard,beforeClose,saveConflict,saveFailed};
}
