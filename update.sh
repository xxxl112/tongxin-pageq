#!/usr/bin/env bash
# 一条命令更新：取最新代码 → 覆盖安装。给使用者用，自己不用记 git。
# 顺序：zip 整包 → 逐文件下载（jsDelivr，国内更通）→ git。前两种都不依赖 git，也不怕 github 443 抖动。
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

# 先问出 main 的最新提交 sha，再按 sha 下文件：
# jsDelivr 的 @main 会被缓存十几小时（拿到的还是旧版），@<sha> 是永久地址，不会旧。
REPO="xxxl112/tongxin-pageq"
ZIP=""
RAW=""
RAW2="https://raw.githubusercontent.com/$REPO/main"
FILES=(pageq.py routes.json VERSION README.md CHANGELOG.md update.sh install.sh
       autoupdate.sh install-autoupdate.sh mirror.sh install.command
       install-windows.ps1 update-windows.ps1)
GET="curl -fsSL --retry 3 --retry-delay 2 --connect-timeout 15 --max-time 90"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
ok=0
echo "== 取最新版本"
SHA="$(curl -fsSL --connect-timeout 10 --max-time 20 \
        -H 'Accept: application/vnd.github+json' \
        "https://api.github.com/repos/$REPO/git/ref/heads/main" 2>/dev/null \
      | sed -n 's/.*"sha": *"\([0-9a-f]\{40\}\)".*/\1/p' | head -1 || true)"
if [ -n "${SHA:-}" ]; then
  ZIP="https://codeload.github.com/$REPO/zip/$SHA"
  RAW="https://cdn.jsdelivr.net/gh/$REPO@$SHA"
  echo "   最新提交 ${SHA:0:8}"
else
  echo "   问不到最新提交（api.github.com 不通），退回 @main"
  ZIP="https://codeload.github.com/$REPO/zip/refs/heads/main"
  RAW="https://cdn.jsdelivr.net/gh/$REPO@main"
fi

# 1) 整包 zip
if $GET "$ZIP" -o "$TMP/main.zip" && unzip -q "$TMP/main.zip" -d "$TMP" 2>/dev/null; then
  SRC="$(find "$TMP" -maxdepth 1 -type d -name 'tongxin-pageq-*' | head -1)"
  if [ -n "$SRC" ] && [ -f "$SRC/VERSION" ]; then
    for f in "${FILES[@]}"; do [ -f "$SRC/$f" ] && cp -f "$SRC/$f" "./$f"; done
    ok=1; echo "   （整包下载）"
  fi
fi

# 2) 逐文件 raw
if [ "$ok" != 1 ]; then
  echo "== 整包不通，逐文件下"
  for f in "${FILES[@]}"; do
    if   $GET "$RAW/$f"  -o "$TMP/$f"; then cp -f "$TMP/$f" "./$f"
    elif $GET "$RAW2/$f" -o "$TMP/$f"; then cp -f "$TMP/$f" "./$f"
    else echo "   下不到 $f"; break; fi
  done
  [ -f VERSION ] && ok=1
fi

# 3) git
if [ "$ok" != 1 ]; then
  echo "== raw 也不通，改用 git"
  export GIT_TERMINAL_PROMPT=0
  GIT="git -c http.version=HTTP/1.1 -c http.lowSpeedLimit=100 -c http.lowSpeedTime=60"
  REMOTES="$(git remote 2>/dev/null || true)"
  for r in ${REMOTES:-}; do
    for _ in 1 2; do
      if $GIT fetch -q "$r" main 2>/dev/null; then
        git reset --hard "$r/main" >/dev/null 2>&1 || git checkout -q -B main "$r/main" 2>/dev/null
        ok=1; echo "== 已从 $r 拉取"; break 2
      fi
      sleep 2
    done
  done
fi

if [ "$ok" != 1 ]; then
  echo "!! 取不到最新版（离线或没权限）。本机继续用 $(cat "$HOME/.local/share/tongxin-pageq/VERSION" 2>/dev/null || echo '未安装')"
  exit 1
fi

NEW="$(cat VERSION)"
INST="$(cat "$HOME/.local/share/tongxin-pageq/VERSION" 2>/dev/null || echo '未安装')"
if [ "$NEW" = "$INST" ]; then echo "== 版本 $NEW 已是最新（仍覆盖安装一次，防止文件损坏）"
else echo "== 已更新 $INST -> $NEW"; fi
bash ./install.sh
echo
echo "== 已到 $(cat VERSION)，直接 pageq --app 应用名 就能用"