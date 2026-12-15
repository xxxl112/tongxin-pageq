#!/usr/bin/env bash
# 自动更新：拉最新 → 和本机已装的版本比，不一样就覆盖安装。
# 远端按顺序试（目前只有一个：GitHub），哪个通用哪个。
# 适合放定时任务；失败一律静默（离线、没权限都不打扰使用者）。
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
LOG="${PAGEQ_LOG:-$HOME/.local/share/tongxin-pageq/update.log}"
INST="${PAGEQ_INSTALL:-$HOME/.local/share/tongxin-pageq}"
BRANCH="${PAGEQ_BRANCH:-main}"
export GIT_TERMINAL_PROMPT=0      # 绝不弹账号密码提示，否则定时任务会挂住
GIT="git -c http.version=HTTP/1.1 -c http.lowSpeedLimit=100 -c http.lowSpeedTime=60"   # 强制 HTTP/1.1（HTTP/2 在部分网络连不上）
mkdir -p "$(dirname "$LOG")" "$INST"

pull_any() {
  local r
  for r in $(git remote); do
    for _ in 1 2 3; do
      if $GIT pull --ff-only -q "$r" "$BRANCH" >/dev/null 2>&1; then
        echo "已从 $r 拉取"
        return 0
      fi
      sleep 3
    done
  done
  return 1
}

{
  echo "--- $(date '+%F %T') 检查更新"
  if ! git rev-parse --git-dir >/dev/null 2>&1; then
    echo "不是 git 仓库，跳过（这种装法请手动下新版覆盖安装）"
    exit 0
  fi
  installed="$(cat "$INST/VERSION" 2>/dev/null || echo '')"
  if ! pull_any; then
    echo "拉取失败（离线或没权限），本次跳过；本机 ${installed:-未安装}"
    exit 0
  fi
  latest="$(cat VERSION 2>/dev/null || echo '')"
  if [ "$installed" = "$latest" ] && [ -f "$INST/pageq.py" ]; then
    echo "已是最新 ${latest}"
    exit 0
  fi
  echo "本机 ${installed:-未安装} -> 仓库 ${latest}，开始安装"
  if bash ./install.sh >>"$LOG" 2>&1; then
    echo "安装完成，当前 $(cat "$INST/VERSION" 2>/dev/null)"
  else
    echo "安装失败，旧版继续可用"
  fi
} >>"$LOG" 2>&1