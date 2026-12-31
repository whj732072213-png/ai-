#!/bin/bash
# 平台自测前置数据种子（docs/plans/35 假设 H3 落地）：
# 清历史失效需求 + 在「项目 3」制造恰好一条失效需求（排序权重置顶，保证列表第一页可见且恢复按钮唯一）。
# 只操作沙箱库（backend/storage/e2e-sandbox/autotest.db），不触碰生产库。
set -euo pipefail
cd "$(dirname "$0")/.."

DB="backend/storage/e2e-sandbox/autotest.db"
if [ ! -f "$DB" ]; then
  echo "沙箱库不存在，请先运行 scripts/start-e2e-sandbox.sh（首次会自动准备）" >&2
  exit 1
fi

# 1. 清历史失效（恢复按钮唯一性前置）
sqlite3 "$DB" "UPDATE requirement SET stale=0, stale_reason=NULL, stale_at=NULL WHERE stale=1;"

# 2. 选项目 3 中一条无保护需求置失效，并把排序权重置顶（needs_review + unknown -> 列表第一页首位）
TID=$(sqlite3 "$DB" "SELECT r.id FROM requirement r JOIN document d ON r.document_id=d.id
  WHERE d.project_id=3 AND r.deleted_at IS NULL AND r.stale=0
    AND COALESCE(r.locked,0)=0 AND COALESCE(r.manual_edited,0)=0
    AND (r.review_status IS NULL OR r.review_status!='approved')
  ORDER BY r.id DESC LIMIT 1;")
if [ -z "$TID" ]; then
  echo "项目 3 没有可用的非保护需求，无法造数" >&2
  exit 1
fi
sqlite3 "$DB" "UPDATE requirement SET stale=1, stale_reason='absent_in_reanalysis', stale_at=datetime('now'),
  review_status='needs_review', reasoning_type='unknown' WHERE id=$TID;"

echo "种子完成：项目 3 恰好一条失效需求 #${TID}（排序首位，恢复按钮唯一）"
