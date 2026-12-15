#!/usr/bin/env bash
# 双击即可：装好/更新「页面取数」小工具，然后打开用法说明。
cd "$(dirname "$0")"
bash ./install.sh
echo
echo "============ 用法 ============"
cat ./README.md
echo
read -n 1 -s -r -p "按任意键关闭窗口"
