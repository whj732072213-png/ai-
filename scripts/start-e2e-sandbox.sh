#!/bin/bash
# Web E2E 平台沙箱实例（docs/plans/34 §7.2 · 决策 H2 已决：V1 手动脚本启动）
# 沙箱 = 同一代码库的第二个进程：127.0.0.1:8100 + 独立数据库目录，
# 与生产实例（8000 / storage/autotest.db）完全隔离；写操作场景只能在本沙箱执行。
#
# 用法：
#   scripts/start-e2e-sandbox.sh        # 首次自动准备沙箱库（生产库在线备份复制）并启动
#   scripts/start-e2e-sandbox.sh stop   # 停止沙箱实例
# 环境变量：
#   E2E_SANDBOX_PORT（默认 8100）
set -euo pipefail
cd "$(dirname "$0")/.."

BACKEND=backend
ROOT="$(pwd)"
VENV="$ROOT/$BACKEND/.venv/bin"
SANDBOX_DIR="$ROOT/$BACKEND/storage/e2e-sandbox"
PORT="${E2E_SANDBOX_PORT:-8100}"
PIDFILE="$SANDBOX_DIR/sandbox.pid"
DB="$SANDBOX_DIR/autotest.db"
RUNS="$SANDBOX_DIR/e2e-runs"

is_sandbox_pid() {
  local pid="$1" cmd cwd port_ok
  [ -n "$pid" ] || return 1
  cmd="$(ps -p "$pid" -o command= 2>/dev/null || true)"
  if [ -n "$cmd" ]; then
    case "$cmd" in
      *"uvicorn app.main:app"*"--port $PORT"*) ;;
      *"uvicorn app.main:app"*"--port=$PORT"*) ;;
      *) return 1 ;;
    esac
  fi
  cwd="$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -1)"
  [ "$cwd" = "$ROOT/$BACKEND" ] || return 1
  port_ok="$(lsof -a -p "$pid" -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | head -1)"
  [ "$port_ok" = "$pid" ] && return 0
  case "$cmd" in *"$ROOT/$BACKEND"*) return 0 ;; esac
  return 1
}

case "${1:-start}" in
  stop)
    if [ -f "$PIDFILE" ]; then
      PID="$(cat "$PIDFILE" 2>/dev/null || true)"
      if is_sandbox_pid "$PID"; then
        kill "$PID" 2>/dev/null || true
        for _ in $(seq 1 20); do
          kill -0 "$PID" 2>/dev/null || break
          sleep 0.2
        done
        echo "沙箱实例已停止（PID ${PID}）"
      else
        echo "PID 文件存在但身份校验失败，未终止任何进程"
      fi
      rm -f "$PIDFILE"
    else
      echo "沙箱实例未在运行"
    fi
    exit 0
    ;;
  start) ;;
  *)
    echo "用法: $0 [start|stop]"
    exit 1
    ;;
esac

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "沙箱实例已在运行（pid $(cat "$PIDFILE")）: http://127.0.0.1:$PORT"
  exit 0
fi

mkdir -p "$SANDBOX_DIR" "$RUNS"

# 首次准备：从生产库在线安全备份复制（沙箱天然携带真实前置数据；不触碰生产库）
if [ ! -f "$DB" ]; then
  echo "首次准备沙箱库：从生产库在线备份复制 → $DB"
  sqlite3 "$BACKEND/storage/autotest.db" ".backup '$DB'"
  chmod 600 "$DB"
  # ADD-P1-01-A：副本中的活跃任务不接管生产进程；清空 PID，避免启动恢复误杀生产 Runner/Chromium。
  # 只修改副本，不触碰生产库；终态历史记录原样保留。
  sqlite3 "$DB" <<'SQL'
UPDATE e2e_run
SET status = 'interrupted',
    error_summary = '沙箱副本启动：不接管生产活跃任务',
    finished_at = CURRENT_TIMESTAMP,
    runner_pid = NULL,
    chromium_pid = NULL
WHERE status IN ('queued', 'preparing', 'running');
SQL
  echo "沙箱副本活跃任务已标 interrupted 并清空 PID（不接管生产进程）"
fi

# 沙箱库迁移到最新（独立 alembic 版本链，不影响生产库）
echo "沙箱库迁移到最新…"
(
  cd "$BACKEND"
  ATP_DATABASE_URL="sqlite:///$DB" "$VENV/python" -m alembic upgrade head >/dev/null
)

# 启动沙箱实例（独立端口/数据库/证据目录；不开全局私网开关）
# 注意：从 backend 目录启动——Settings(env_file=".env") 相对 CWD 解析，
# 否则读不到 backend/.env（ATP_SECRET_KEY 等），AI 密钥解密会降级。
cd "$ROOT/$BACKEND"
ATP_DATABASE_URL="sqlite:///$DB" \
ATP_ALLURE_RESULTS_DIR="$SANDBOX_DIR/allure-results" \
ATP_E2E_RUNS_ROOT="$RUNS" \
nohup "$VENV/python" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" \
  > "$SANDBOX_DIR/sandbox.log" 2>&1 &
SANDBOX_PID=$!
cd "$ROOT"
echo "$SANDBOX_PID" > "$PIDFILE"

sleep 3
if curl -sf "http://127.0.0.1:$PORT/health" > /dev/null; then
  echo "沙箱实例已启动: http://127.0.0.1:$PORT (pid $(cat "$PIDFILE"), 数据库 $DB)"
else
  echo "沙箱实例启动失败，日志: $SANDBOX_DIR/sandbox.log" >&2
  exit 1
fi
