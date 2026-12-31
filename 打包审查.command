#!/bin/bash
set -u

# 一键打包审查：源码+文档，排除 .venv/node_modules/dist/storage/.env 等运行产物。
# 双击运行后，在项目根目录生成 autotest-platform-review-时间戳.tar.gz。
# 注意：macOS /usr/bin/tar（bsdtar）不支持 --exclude，统一用 -X 排除清单（GNU tar 同样兼容）。

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT" || exit 1

pause() {
  if [ -t 0 ]; then
    read -n 1 -r -s -p "按任意键关闭此窗口..."
    echo
  fi
}

STAMP="$(date '+%Y%m%d-%H%M%S')"
OUT="autotest-platform-review-$STAMP.tar.gz"

EXCL_FILE="$(mktemp)"
cleanup() { rm -f "$EXCL_FILE"; }
trap cleanup EXIT

cat > "$EXCL_FILE" <<'EOF'
backend/.venv
backend/.env
backend/storage
backend/.hypothesis
docs/archive/*.zip
frontend/.env*
frontend/node_modules
frontend/dist
.pytest_cache
.tmp
__pycache__
*.pyc
.DS_Store
.~*
.coverage
EOF

echo "项目根：$ROOT"
echo "正在打包（排除 .venv / node_modules / dist / storage / .env / 缓存）..."

tar -czf "$OUT" -X "$EXCL_FILE" \
  AGENTS.md README.md CHANGELOG.md 审查指南.md .gitignore docs backend frontend 启动平台.command 停止平台.command 打包审查.command 2>/dev/null || {
  echo "打包失败，请检查项目文件"
  pause
  exit 1
}

SIZE="$(ls -lh "$OUT" | awk '{print $5}')"
echo "完成：$ROOT/${OUT}（${SIZE}）"
echo "校验（应无输出）："
tar -tzf "$OUT" | grep -E "backend/storage/|backend/\.env$|/\.venv/|node_modules|frontend/dist|__pycache__|\.pyc$|\.DS_Store|\.pytest_cache" || true
echo "该包可直接发给 AI 或他人审查（不含密钥、数据库与依赖目录）。"
pause
