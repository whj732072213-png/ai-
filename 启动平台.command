#!/bin/bash
set -u

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT" || exit 1
if [ -f "$ROOT/scripts/prefer-supported-node.sh" ]; then
  . "$ROOT/scripts/prefer-supported-node.sh"
fi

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

open_platform() {
  echo "接口入口：左侧 自动化测试 → 接口自动化 → 接口回归 / 接口环境"
  # 新地址触发文档导航，避免继续停留在更新前的页面；不携带业务信息。
  open "http://127.0.0.1:8000/?launch=$(date +%s)"
}

BUILD_DIR=""
cleanup_build() {
  if [ -n "$BUILD_DIR" ] && [ -d "$BUILD_DIR" ]; then rm -rf -- "$BUILD_DIR"; fi
}
trap cleanup_build EXIT

# 已运行也要检查构建。只更新静态文件，不停止服务或运行中的任务。
if [ -n "$FRONTEND" ]; then
  NEED_BUILD=0
  if [ ! -f "$FRONTEND/dist/index.html" ]; then
    NEED_BUILD=1
  else
    for source in "$FRONTEND/src" "$FRONTEND/public" "$FRONTEND/scripts" \
      "$FRONTEND/index.html" "$FRONTEND"/package*.json "$FRONTEND"/tsconfig*.json \
      "$FRONTEND"/vite.config.* "$ROOT/scripts/check-node-version.mjs"; do
      [ -e "$source" ] || continue
      if [ -n "$(find "$source" -type f -newer "$FRONTEND/dist/index.html" -print -quit)" ]; then
        NEED_BUILD=1
        break
      fi
    done
  fi
  if [ "$NEED_BUILD" = 1 ]; then
    if ! command -v npm >/dev/null 2>&1; then
      echo "错误：前端构建缺失或已过期，但未找到 npm；未打开旧页面"
      pause
      exit 1
    fi
    cd "$FRONTEND" || exit 1
    if [ ! -d node_modules ]; then
      echo "安装前端依赖..."
      npm install --no-audit --no-fund || { echo "npm install 失败"; pause; exit 1; }
    fi
    echo "前端构建缺失或已过期，正在构建最新页面..."
    BUILD_DIR="$(mktemp -d "${TMPDIR:-/tmp}/autotest-frontend.XXXXXX")" || exit 1
    npm run build -- --outDir "$BUILD_DIR/content" || { echo "前端构建失败，保留原页面文件"; pause; exit 1; }
    # 先发布资源、最后替换入口；保留旧哈希资源供已打开的标签页使用。
    mv "$BUILD_DIR/content/index.html" "$BUILD_DIR/index.html" || exit 1
    mkdir -p "$FRONTEND/dist" || exit 1
    cp -R "$BUILD_DIR/content/." "$FRONTEND/dist/" || exit 1
    mv "$BUILD_DIR/index.html" "$FRONTEND/dist/index.html" || exit 1
    cleanup_build
    BUILD_DIR=""
  fi
fi

if curl -sf http://127.0.0.1:8000/health >/dev/null 2>&1; then
  echo "平台已在运行，打开最新页面：http://127.0.0.1:8000"
  open_platform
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
    open_platform
    pause
    exit 0
  fi
  sleep 1
done

echo "启动超时，请查看日志：$BACKEND/storage/platform.log"
pause
exit 1
