#!/bin/bash
set -eu
umask 077
ROOT="$(cd "$(dirname "$0")" && pwd -P)"
cd "$ROOT"
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:/usr/sbin:/sbin"
if ! command -v node >/dev/null 2>&1 && [ -s "$HOME/.nvm/nvm.sh" ]; then
  set +u
  . "$HOME/.nvm/nvm.sh"
  set -u
fi
if [ -f "$ROOT/scripts/prefer-supported-node.sh" ]; then
  . "$ROOT/scripts/prefer-supported-node.sh"
fi
PY="$ROOT/backend/.venv/bin/python"
if [ ! -x "$PY" ] || [ ! -f "$ROOT/frontend/dist/index.html" ]; then
    echo "请先在本项目完成环境安装并启动平台。"
    exit 1
fi
mkdir -p "$HOME/.autotest-releases"
OUT="$(mktemp -d "$HOME/.autotest-releases/selfcheck-XXXXXXXX")/ui"
echo "在临时库中运行平台自检，结果写入 $OUT"
"$PY" -I -B -u "$ROOT/scripts/run-platform-selfcheck.py" --output "$OUT"
