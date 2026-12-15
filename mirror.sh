#!/usr/bin/env bash
# 发版：一条命令把当前提交推到 GitHub（唯一远端）。
# 令牌从环境变量 PAGEQ_GH_TOKEN，或 ~/.config/secp/github.env 里的 GH_TOKEN 读。
# 令牌只在本次命令里用到，remote 始终是不含令牌的干净地址。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
BRANCH="${PAGEQ_BRANCH:-main}"
GH_USER="${PAGEQ_GH_USER:-xxxl112}"
GH_REPO="${PAGEQ_GH_REPO:-tongxin-pageq}"
CLEAN="https://github.com/${GH_USER}/${GH_REPO}.git"

if [ -z "${PAGEQ_GH_TOKEN:-}" ] && [ -f "$HOME/.config/secp/github.env" ]; then
  # shellcheck disable=SC1091
  . "$HOME/.config/secp/github.env"
  PAGEQ_GH_TOKEN="${GH_TOKEN:-}"
fi
if [ -z "${PAGEQ_GH_TOKEN:-}" ]; then
  echo "!! 缺 GitHub 令牌：export PAGEQ_GH_TOKEN=... 或在 ~/.config/secp/github.env 写 GH_TOKEN=..."
  exit 1
fi

echo "== 推 GitHub"
git -c http.version=HTTP/1.1 push "https://${GH_USER}:${PAGEQ_GH_TOKEN}@github.com/${GH_USER}/${GH_REPO}.git" "$BRANCH"

if git remote | grep -qx origin; then
  git remote set-url origin "$CLEAN"
else
  git remote add origin "$CLEAN"
fi
echo "== 已发 $(cat VERSION)：$CLEAN"