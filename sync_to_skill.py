#!/usr/bin/env python3
"""把 pageq 仓库里的运行文件同步到主 skill 的内置副本，避免两份漂移。"""
import os, shutil, sys
SRC = os.path.dirname(os.path.abspath(__file__))
DST = os.path.expanduser("~/Library/Application Support/Doubao/Default/.doubao/agent_mode/workspace/.user_skills/tongxin-data-query/scripts/pageq")
FILES = ["pageq.py","llm.py","selftest.py","howto_sync.py","howto.json","flows.json",
         "routes.json","routes_dead.json","my_course_api.py","my_course.py","VERSION"]
def main():
    os.makedirs(DST, exist_ok=True)
    n = 0
    for f in FILES:
        p = os.path.join(SRC, f)
        if os.path.exists(p):
            shutil.copy2(p, os.path.join(DST, f)); n += 1
    print(f"已同步 {n} 个文件 → {DST}")
if __name__ == "__main__":
    main()
