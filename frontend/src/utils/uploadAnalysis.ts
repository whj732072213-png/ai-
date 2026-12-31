import type { Router } from "vue-router";

// Exactly one explicit upload confirmation can start analysis. Never encode a command
// in history or storage: reload, opening a link, and Back must be read-only.
type ConfirmedUpload = { project:number; document:number; version:number; local?:boolean };
let pending: ConfirmedUpload | undefined;

export async function openConfirmedUpload(router: Router, upload: ConfirmedUpload) {
  pending = upload;
  try {
    await router.push({path:"/requirements", query:{
      project_id:String(upload.project), document_id:String(upload.document), review_status:"all",
    }});
  } finally {
    if (pending===upload) pending = undefined;
  }
}

export function takeConfirmedUpload() {
  const upload = pending;
  pending = undefined;
  return upload;
}
