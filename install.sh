#!/usr/bin/env bash
# 安装 / 更新「页面取数」小工具。可重复执行：每次都覆盖成当前包里的版本。
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="${1:-$HOME/.local/share/tongxin-pageq}"

echo "== 安装到 $DEST"
mkdir -p "$DEST/shots"
cp "$SRC/pageq.py" "$SRC/routes.json" "$SRC/VERSION" "$DEST/"
[ -f "$SRC/flows.json" ] && cp "$SRC/flows.json" "$DEST/"
[ -f "$SRC/my_course_api.py" ] && cp "$SRC/my_course_api.py" "$DEST/"
[ -f "$SRC/llm.py" ] && cp "$SRC/llm.py" "$DEST/"
[ -f "$SRC/selftest.py" ] && cp "$SRC/selftest.py" "$DEST/"
[ -f "$SRC/howto.json" ] && cp "$SRC/howto.json" "$DEST/"
[ -f "$SRC/howto_sync.py" ] && cp "$SRC/howto_sync.py" "$DEST/"
chmod +x "$DEST/pageq.py"

# 解释器：优先用本工具自己的 .venv，其次 PYTHON 环境变量，再次本机已有的带 playwright 的 python。
# 一旦选定就记绝对路径——只记 "python3" 会随 PATH 变（被别的 python3 顶掉，pageq 就跑不起来）。
PY=""
if [ -x "$DEST/.venv/bin/python" ] && "$DEST/.venv/bin/python" -c "import playwright" >/dev/null 2>&1; then
  PY="$DEST/.venv/bin/python"
fi
if [ -z "$PY" ] && [ -n "${PYTHON:-}" ]; then
  PY="$(command -v "$PYTHON" 2>/dev/null || printf '%s' "$PYTHON")"
fi
if [ -z "$PY" ]; then
  PY="$(command -v python3 2>/dev/null || true)"
fi
[ -n "$PY" ] || { echo "!! 找不到 python3，请先装 Python 3.9+"; exit 1; }
echo "== 解释器 $("$PY" -V 2>&1)  ($PY)"

if ! "$PY" -c "import playwright" >/dev/null 2>&1; then
  # 先试本机已有的装了 playwright 的 python，再试 venv，最后才动系统 pip
  for cand in "$HOME/Doubao/chats/2026-10-27/new-chat/browser-agent/venv/bin/python" \
              "$HOME/Doubao/chats/2026-11-26/new-chat-1/browser-agent/.venv/bin/python" \
              "$HOME/Doubao/chats/2026-11-12/new-chat/.venv_img/bin/python"; do
    if [ -x "$cand" ] && "$cand" -c "import playwright" >/dev/null 2>&1; then
      PY="$cand"; echo "== 复用已有环境 $PY"; break
    fi
  done
fi

if ! "$PY" -c "import playwright" >/dev/null 2>&1; then
  echo "== 建独立 venv（不改系统 python）"
  [ -e "$DEST/.venv" ] && rm -rf "$DEST/.venv"   # 旧的坏了就重建
  "$PY" -m venv "$DEST/.venv"
  PY="$DEST/.venv/bin/python"
  "$PY" -m pip install --quiet --upgrade pip
  "$PY" -m pip install --quiet playwright
  "$PY" -m playwright install chromium
fi

if ! "$PY" -c "import playwright" >/dev/null 2>&1; then
  echo "!! playwright 装不上，请手动执行：$PY -m pip install playwright && $PY -m playwright install chromium"
  exit 1
fi

case "$PY" in
  /*) ;;
  *) PY="$(command -v "$PY" 2>/dev/null || printf '%s' "$PY")" ;;
esac
printf '%s\n' "$PY" > "$DEST/.python"
echo "== 用 $PY 运行"

ACCT=""
for cand in "$HOME/txgy/chats/2026-11-26/new-chat-1/tongxin/config/account.json" \
            "$HOME/Doubao/chats/2026-11-26/new-chat-1/tongxin/config/account.json"; do
  if [ -f "$cand" ]; then ACCT="$cand"; break; fi
done
if [ -z "$ACCT" ]; then
  ACCT="$HOME/txgy/chats/2026-11-26/new-chat-1/tongxin/config/account.json"
  mkdir -p "$(dirname "$ACCT")"
  cat > "$ACCT" <<'JSON'
{"site": "https://secp.zj-caiyu.com", "user": "填账号", "password": "填密码"}
JSON
  chmod 600 "$ACCT"
  echo "!! 已放账号模板：$ACCT —— 请填上账号密码（或复制本机已有的那份过去）"
else
  echo "== 账号文件已存在：$ACCT"
fi

BIN="$HOME/.local/bin"
mkdir -p "$BIN"
cat > "$BIN/pageq" <<EOF
#!/usr/bin/env bash
exec "\$(cat "$DEST/.python")" "$DEST/pageq.py" "\$@"
EOF
chmod +x "$BIN/pageq"

echo "== 版本 $(cat "$DEST/VERSION") 安装完成"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "提示：把 $BIN 加进 PATH，就能直接用 pageq 命令" ;; esac
echo "试一下：pageq --list  或  pageq --app 值周管理"