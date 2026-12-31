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

# 只认“当前项目 backend 目录 + uvicorn app.main:app + 8000 端口”的进程，避免误杀沙箱/其他项目。
is_platform_pid() {
  local pid="$1" cmd cwd port_ok
  [ -n "$pid" ] || return 1
  cmd="$(ps -p "$pid" -o command= 2>/dev/null || true)"
  if [ -n "$cmd" ]; then
    case "$cmd" in
      *"uvicorn app.main:app"*"--port 8000"*) ;;
      *"uvicorn app.main:app"*"--port=8000"*) ;;
      *) return 1 ;;
    esac
  fi
  # ps 在受限环境可能不可用：用 lsof 的 cwd + 8000 监听做等价身份校验。
  cwd="$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -1)"
  [ -n "$BACKEND" ] && [ "$cwd" = "$BACKEND" ] || return 1
  port_ok="$(lsof -a -p "$pid" -iTCP:8000 -sTCP:LISTEN -t 2>/dev/null | head -1)"
  [ "$port_ok" = "$pid" ] && return 0
  case "$cmd" in *"$BACKEND"*) return 0 ;; esac
  return 1
}

stop_pid() {
  local pid="$1" reason="$2"
  if ! is_platform_pid "$pid"; then
    echo "跳过 PID ${pid}：命令行/工作目录不属于当前平台（${reason}）"
    return 1
  fi
  kill "$pid" 2>/dev/null || true
  for _ in $(seq 1 20); do
    kill -0 "$pid" 2>/dev/null || { echo "已停止平台（PID ${pid}）"; return 0; }
    sleep 0.2
  done
  echo "已发送停止信号，但进程 PID ${pid} 仍在运行，请检查日志：${BACKEND}/storage/platform.log"
  return 1
}

STOPPED=0
PID=""
if [ -n "$BACKEND" ] && [ -f "$BACKEND/storage/platform.pid" ]; then
  PID="$(cat "$BACKEND/storage/platform.pid" 2>/dev/null || true)"
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    stop_pid "$PID" "PID 文件" && STOPPED=1
  else
    echo "PID 文件存在但进程未运行，清理中"
  fi
  rm -f "$BACKEND/storage/platform.pid"
else
  echo "未找到 PID 文件，按 8000 端口精确查找"
fi

# 兜底：只处理监听 8000 且身份校验通过的进程；不再使用全局 pkill。
if command -v lsof >/dev/null 2>&1; then
  for pid in $(lsof -nP -iTCP:8000 -sTCP:LISTEN -t 2>/dev/null); do
    if [ "$STOPPED" -eq 1 ]; then break; fi
    stop_pid "$pid" "8000 端口" && STOPPED=1
  done
fi

if [ "$STOPPED" -eq 0 ]; then
  echo "未发现当前项目的运行中平台（可能已停止，或未通过身份校验）"
fi

pause
