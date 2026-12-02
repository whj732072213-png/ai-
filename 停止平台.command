#!/bin/bash
set -u

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT" || exit 1

pause() {
  if [ -t 0 ]; then
    read -n 1 -r -s -p "按任意键关闭此窗口..."
    echo
  fi
}

BACKEND=""
while IFS= read -r f; do
  BACKEND="$(cd "$(dirname "$f")/.." && pwd)"
  break
done < <(find "$ROOT" -maxdepth 5 -path '*/app/main.py' -not -path '*/node_modules/*' -not -path '*/.venv/*' 2>/dev/null | head -1)

PID=""
if [ -n "$BACKEND" ] && [ -f "$BACKEND/storage/platform.pid" ]; then
  PID="$(cat "$BACKEND/storage/platform.pid" 2>/dev/null || true)"
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null || true
    echo "已停止平台（PID ${PID}）"
  else
    echo "PID 文件存在但进程未运行，清理中"
  fi
  rm -f "$BACKEND/storage/platform.pid"
else
  echo "未找到 PID 文件，尝试按进程名停止"
fi

if pkill -f "uvicorn app.main:app" 2>/dev/null; then
  echo "已按进程名停止 uvicorn"
fi

pause
