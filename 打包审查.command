#!/bin/bash
set -u

# 一键打包审查：源码+文档，排除 .venv/node_modules/dist/storage/.env 等运行产物。
# 双击运行后，在项目根目录生成 autotest-platform-review-时间戳.tar.gz。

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

echo "项目根：$ROOT"
echo "正在打包（排除 .venv / node_modules / dist / storage / .env / 缓存）..."

tar \
  --exclude='backend/.venv' \
  --exclude='backend/storage' \
  --exclude='backend/.env' \
  --exclude='frontend/node_modules' \
  --exclude='frontend/dist' \
  --exclude='.pytest_cache' \
  --exclude='__pycache__' \
  --exclude='.DS_Store' \
  --exclude='.~*' \
  --exclude='*.pyc' \
  -czf "$OUT" \
  AGENTS.md README.md CHANGELOG.md 审查指南.md .gitignore docs backend frontend 启动平台.command 停止平台.command 打包审查.command 2>/dev/null || {
  echo "打包失败，请检查项目文件"
  pause
  exit 1
}

SIZE="$(ls -lh "$OUT" | awk '{print $5}')"
echo "完成：$ROOT/$OUT（$SIZE）"
echo "该包可直接发给 AI 或他人审查（不含密钥、数据库与依赖目录）。"
pause
