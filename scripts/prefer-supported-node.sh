# 供两个本机入口加载。沿用项目版本策略，缺失或版本太低时才尝试本机已有安装。
if [ -n "${HOME:-}" ] && [ -f "$ROOT/scripts/check-node-version.mjs" ] &&
   [ -x "$HOME/.npm-global/bin/node" ] && [ -x "$HOME/.npm-global/bin/npm" ] &&
   ! node "$ROOT/scripts/check-node-version.mjs" >/dev/null 2>&1 &&
   "$HOME/.npm-global/bin/node" "$ROOT/scripts/check-node-version.mjs" >/dev/null 2>&1; then
  export PATH="$HOME/.npm-global/bin:$PATH"
fi
