#!/usr/bin/env bash
# 给这台机器装一个定时任务：每天自动检查更新（默认 08:30）。
# 只对 git 克隆版有效；zip 装法的机器会跳过。
# 每天定时检查；另外每次开机/登录也会先查一次（补上关机/睡过头错过的）。
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOUR="${1:-8}"
MIN="${2:-30}"
LABEL="com.zjcaixu.pageq.autoupdate"
PL="$HOME/Library/LaunchAgents/$LABEL.plist"
OUT="$HOME/.local/share/tongxin-pageq"

mkdir -p "$HOME/Library/LaunchAgents" "$OUT"

cat > "$PL" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$DIR/autoupdate.sh</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key><integer>$HOUR</integer>
    <key>Minute</key><integer>$MIN</integer>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$OUT/launchd.out.log</string>
  <key>StandardErrorPath</key><string>$OUT/launchd.err.log</string>
</dict>
</plist>
EOF

launchctl unload "$PL" >/dev/null 2>&1 || true
launchctl load "$PL"
echo "== 已启用：每天 ${HOUR}:$(printf '%02d' "$MIN") 自动检查更新"
echo "== 脚本：$DIR/autoupdate.sh"
echo "== 日志：$OUT/update.log"
echo "== 立刻试跑一次：bash $DIR/autoupdate.sh && tail -5 $OUT/update.log"