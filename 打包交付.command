#!/bin/bash
set -u

# ============================================================
# 对外交付包 / 源码交付包 打包脚本（可重复使用，2026-12-04 起）
# ============================================================
# 用法：
#   双击运行                           → 对外交付包（普通使用者安装包，含前端构建产物）
#   bash 打包交付.command source        → 源码交付包（开发者版，含前端源码，不含 dist）
#
# 规则（两条原则）：
#   1) 只排除「包内容」，绝不从仓库删除内部文件，不改动任何版本 tag；
#   2) 打包内容 = 运行所需源码 + 必要前端产物 + 迁移文件 + 用户说明 + 对外变更记录
#      + 脱敏环境示例；排除内部规划/归档/验收报告/测试证据/本机数据/真实密钥/缓存/开发依赖。
#
# 对外交付包（普通使用者安装包）包含：
#   - 后端运行源码：backend/app、backend/migrations、backend/alembic.ini、backend/requirements.txt
#   - 前端构建产物：frontend/dist（开箱即用，无需 Node 构建）
#   - 用户使用说明：docs/05-平台使用说明.md、docs/18-平台用户使用手册.docx
#   - 对外变更记录：CHANGELOG.md、README.md
#   - 脱敏环境配置示例：backend/.env.example（API Key/Secret 均为空占位）
#   - macOS 一键启动/停止：启动平台.command、停止平台.command
#   不包含：backend/tests（测试代码）、任何内部文档（docs/00/04/06/08/13、plans/、releases/、
#           archive/、test-reports/、assets/、tools/）、AGENTS.md、审查指南.md、打包脚本。
#
# 源码交付包（开发者版）在上述基础上：
#   - 前端改含完整源码（src/public/scripts/配置），不含 dist（开发者自行构建）
#   - 包含 backend/tests 全量测试（开发者自行回归）
#
# 两者共同排除：本机数据库与运行数据（backend/storage/）、真实 backend/.env 及前端本机环境文件、
#   缓存（__pycache__/.pytest_cache/.tmp/.DS_Store/*.pyc）、开发依赖（.venv/node_modules）。
# ============================================================

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT" || exit 1

MODE="${1:-delivery}"
STAMP="$(date '+%Y%m%d-%H%M%S')"

pause() {
  if [ -t 0 ]; then
    read -n 1 -r -s -p "按任意键关闭此窗口..."
    echo
  fi
}

COMMON=(
  README.md CHANGELOG.md
  backend/app backend/migrations backend/alembic.ini backend/requirements.txt backend/.env.example
  "docs/05-平台使用说明.md" "docs/18-平台用户使用手册.docx"
  启动平台.command 停止平台.command
)

EXCL_FILE="$(mktemp)"
cleanup() { rm -f "$EXCL_FILE"; }
trap cleanup EXIT

# macOS /usr/bin/tar（bsdtar）不支持 --exclude，统一用 -X 排除清单（GNU tar 同样兼容）
cat > "$EXCL_FILE" <<'EOF'
backend/.venv
backend/.env
backend/storage
backend/.hypothesis
frontend/.env*
frontend/node_modules
.pytest_cache
.tmp
__pycache__
*.pyc
.DS_Store
.~*
.coverage
EOF

if [ "$MODE" = "source" ]; then
  OUT="autotest-platform-source-$STAMP.tar.gz"
  echo "模式：源码交付包（开发者版，含前端源码与测试，不含 dist）"
  EXTRA=(backend/tests frontend)
  echo "frontend/dist" >> "$EXCL_FILE"
else
  OUT="autotest-platform-delivery-$STAMP.tar.gz"
  echo "模式：对外交付包（普通使用者安装包，含前端构建产物，不含测试）"
  if [ ! -f "frontend/dist/index.html" ]; then
    echo "缺少前端构建产物 frontend/dist/，请先执行：cd frontend && npm run build"
    pause
    exit 1
  fi
  EXTRA=(frontend/dist)
fi

echo "项目根：$ROOT"
echo "正在打包 → $OUT ..."

tar -czf "$OUT" -X "$EXCL_FILE" "${COMMON[@]}" "${EXTRA[@]}" 2>/dev/null || {
  echo "打包失败，请检查项目文件"
  pause
  exit 1
}

echo "完成：$(ls -lh "$OUT" | awk '{print $5, $NF}')"
echo "校验（应无输出）："
tar -tzf "$OUT" | grep -E "backend/storage/|backend/\.env$|/test-reports/|/plans/|/releases/|/archive/|__pycache__|\.pyc$|node_modules|\.DS_Store" || true
echo "关键内容确认："
tar -tzf "$OUT" | grep -E "backend/app/main.py|backend/migrations/|alembic.ini|requirements.txt|\.env.example|docs/05-|docs/18-|CHANGELOG.md|README.md" | head -12
pause
