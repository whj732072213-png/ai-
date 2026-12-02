#!/bin/bash
set -u

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT" || exit 1

pause() {
  if [ -t 0 ]; then
    read -n 1 -r -s -p "按任意键关闭此窗口（平台会继续在后台运行）..."
    echo
  fi
}

find_backend() {
  local f
  while IFS= read -r f; do
    (cd "$(dirname "$f")/.." && pwd)
    return 0
  done < <(find "$ROOT" -maxdepth 5 -path '*/app/main.py' -not -path '*/node_modules/*' -not -path '*/.venv/*' 2>/dev/null | head -1)
  return 1
}

find_frontend() {
  local p d
  while IFS= read -r p; do
    d="$(dirname "$p")"
    if [ -f "$d/src/main.ts" ] || [ -f "$d/src/main.js" ]; then
      echo "$d"
      return 0
    fi
  done < <(find "$ROOT" -maxdepth 4 -name package.json -not -path '*/node_modules/*' 2>/dev/null)
  if [ -f "$ROOT/frontend/package.json" ]; then
    echo "$ROOT/frontend"
    return 0
  fi
  return 1
}

BACKEND="$(find_backend || true)"
if [ -z "$BACKEND" ]; then
  echo "错误：未找到后端 app/main.py"
  pause
  exit 1
fi
FRONTEND="$(find_frontend || true)"

echo "项目根：$ROOT"
echo "后端目录：$BACKEND"
if [ -n "$FRONTEND" ]; then echo "前端目录：$FRONTEND"; else echo "前端目录：未找到（将只启动后端/API）"; fi

if curl -sf http://127.0.0.1:8000/health >/dev/null 2>&1; then
  echo "平台已在运行，直接打开浏览器：http://127.0.0.1:8000"
  open http://127.0.0.1:8000
  pause
  exit 0
fi

PY="$BACKEND/.venv/bin/python"
if [ ! -x "$PY" ]; then
  PY="$(command -v python3 || true)"
fi
if [ -z "$PY" ]; then
  echo "错误：未找到 Python（建议使用 backend/.venv）"
  pause
  exit 1
fi
echo "Python：$PY"

if [ ! -f "$BACKEND/.env" ] && [ -f "$BACKEND/.env.example" ]; then
  cp "$BACKEND/.env.example" "$BACKEND/.env"
  echo "已生成 $BACKEND/.env"
  echo "提示：如需 AI 功能，请填写 ATP_LLM_API_KEY 与 ATP_SECRET_KEY"
fi

if [ -n "$FRONTEND" ] && [ ! -f "$FRONTEND/dist/index.html" ]; then
  if ! command -v npm >/dev/null 2>&1; then
    echo "错误：未找到 npm，无法构建前端"
    pause
    exit 1
  fi
  cd "$FRONTEND" || exit 1
  if [ ! -d node_modules ]; then
    echo "安装前端依赖..."
    npm install --no-audit --no-fund || { echo "npm install 失败"; pause; exit 1; }
  fi
  echo "构建前端..."
  npm run build || { echo "前端构建失败"; pause; exit 1; }
fi

cd "$BACKEND" || exit 1
mkdir -p storage

echo "初始化/升级数据库..."
"$PY" -m app.cli initdb || { echo "数据库初始化失败"; pause; exit 1; }

echo "启动后端服务..."
nohup "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 > "$BACKEND/storage/platform.log" 2>&1 &
PID=$!
echo "$PID" > "$BACKEND/storage/platform.pid"

for _ in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8000/health >/dev/null 2>&1; then
    echo "平台已启动：http://127.0.0.1:8000"
    echo "日志：$BACKEND/storage/platform.log"
    open http://127.0.0.1:8000
    pause
    exit 0
  fi
  sleep 1
done

echo "启动超时，请查看日志：$BACKEND/storage/platform.log"
pause
exit 1
