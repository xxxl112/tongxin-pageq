#!/usr/bin/env bash
# 一条命令更新：取最新代码 → 覆盖安装。给使用者用，自己不用记 git。
# 顺序：zip 整包 → 逐文件下载（jsDelivr，国内更通）→ git。前两种都不依赖 git，也不怕 github 443 抖动。
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

RAW="https://cdn.jsdelivr.net/gh/xxxl112/tongxin-pageq@main"
RAW2="https://raw.githubusercontent.com/xxxl112/tongxin-pageq/main"
ZIP="https://codeload.github.com/xxxl112/tongxin-pageq/zip/refs/heads/main"
FILES=(pageq.py llm.py selftest.py howto.json howto_sync.py routes.json flows.json my_course_api.py my_course.py VERSION README.md CHANGELOG.md install.sh
       autoupdate.sh install-autoupdate.sh mirror.sh install.command
       install-windows.ps1 update-windows.ps1)
GET="curl -fsSL --retry 3 --retry-delay 2 --connect-timeout 15 --max-time 90"

# 只升不降：远端比本机旧时保留本机，不覆盖。
# 背景：本脚本原来下载完就无条件 cp 覆盖 + install，本地已经改好、验证过但还没发布
# 的版本（比如修了个 bug 只在本机），会被每天定时任务自动盖回远端旧版，改动凭空消失。
# 要强制回退到远端版本：FORCE=1 bash update.sh
newer() {  # $1 比 $2 新则返回 0
  python3 - "$1" "$2" 2>/dev/null <<'PYEOF'
import sys
def key(v):
    out = []
    for part in str(v).strip().split("."):
        num = ""
        for ch in part:
            if ch.isdigit():
                num += ch
            else:
                break
        out.append(int(num) if num else 0)
    return out
try:
    sys.exit(0 if key(sys.argv[1]) > key(sys.argv[2]) else 1)
except Exception:
    sys.exit(1)
PYEOF
}

LOCAL_VER="$(cat ./VERSION 2>/dev/null || echo 0)"
keep_local() {
  echo "   远端 $1 比本地 $LOCAL_VER 旧，保留本地版本（确要回退：FORCE=1 bash update.sh）"
  echo "== 已保留本机 $LOCAL_VER"
  exit 0
}

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
ok=0
echo "== 取最新版本"

# 1) 整包 zip
if $GET "$ZIP" -o "$TMP/main.zip" && unzip -q "$TMP/main.zip" -d "$TMP" 2>/dev/null; then
  SRC="$(find "$TMP" -maxdepth 1 -type d -name 'tongxin-pageq-*' | head -1)"
  if [ -n "$SRC" ] && [ -f "$SRC/VERSION" ]; then
    if [ "${FORCE:-0}" != "1" ] && newer "$LOCAL_VER" "$(cat "$SRC/VERSION")"; then
      keep_local "$(cat "$SRC/VERSION")"
    fi
    for f in "${FILES[@]}"; do [ -f "$SRC/$f" ] && cp -f "$SRC/$f" "./$f"; done
    ok=1; echo "   （整包下载）"
  fi
fi

# 2) 逐文件 raw
if [ "$ok" != 1 ]; then
  echo "== 整包不通，逐文件下"
  # 逐文件是边下边覆盖，先单独取一次远端 VERSION 判断新旧，别下到一半才被降级
  if $GET "$RAW/VERSION" -o "$TMP/VERSION" 2>/dev/null || $GET "$RAW2/VERSION" -o "$TMP/VERSION" 2>/dev/null; then
    if [ "${FORCE:-0}" != "1" ] && newer "$LOCAL_VER" "$(cat "$TMP/VERSION")"; then
      keep_local "$(cat "$TMP/VERSION")"
    fi
  fi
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
        RV="$(git show "$r/main:VERSION" 2>/dev/null || echo 0)"
        if [ "${FORCE:-0}" != "1" ] && newer "$LOCAL_VER" "$RV"; then
          keep_local "$RV"
        fi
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
# update.sh 自己不就地覆盖（边跑边改会把脚本写坏）：先放到临时位置，进程退出后再替换
if [ -n "${SRC:-}" ] && [ -f "$SRC/update.sh" ] && [ -f "$SRC/update-windows.ps1" ]; then
  NEWSH="/tmp/pageq-update-$$.sh"
  cp -f "$SRC/update.sh" "$NEWSH"
  ( sleep 1; mv -f "$NEWSH" "$PWD/update.sh" && chmod +x "$PWD/update.sh" ) >/dev/null 2>&1 &
fi
echo
echo "== 已到 $(cat VERSION)，直接 pageq --app 应用名 就能用"