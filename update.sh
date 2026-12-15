#!/usr/bin/env bash
# 一条命令更新：拉最新代码 → 覆盖安装。给使用者用，自己不用记 git。
# 远端自动挑：有几个试几个，第一个通的就用。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
BRANCH="${PAGEQ_BRANCH:-main}"
export GIT_TERMINAL_PROMPT=0
GIT="git -c http.version=HTTP/1.1 -c http.lowSpeedLimit=100 -c http.lowSpeedTime=60"
echo "== 拉取最新版本"
ok=0
for r in $(git remote); do
  for _ in 1 2 3; do
    if $GIT pull --ff-only -q "$r" "$BRANCH"; then echo "== 已从 $r 拉取"; ok=1; break 2; fi
    sleep 3
  done
done
if [ "$ok" != 1 ]; then
  echo "!! 所有远端都拉不到（离线或没权限）。本机继续用 $(cat "$HOME/.local/share/tongxin-pageq/VERSION" 2>/dev/null || echo '未安装')"
  exit 1
fi
echo "== 当前版本 $(cat VERSION)"
bash ./install.sh
echo
echo "== 已更新到 $(cat VERSION)，直接 pageq --app 应用名 就能用"