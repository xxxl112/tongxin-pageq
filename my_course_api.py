#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""我的课表：登录 → 进「智慧课表」→ 读「老师课表」接口 → 只取今天的课。

为什么要走接口：老师课表的左侧树按学科分组、默认只展开一个学科，本人在树里搜不到；
而页面自己就是调 /api/course/curriculum/teacherCourses 拿数据的，直接按本人 userId 问即可，稳且快。

用法：
  python3 my_course.py                  # 用当前登录态，账号本人，今天
  python3 my_course.py --school 钉软     # 重新登录并切机构
  python3 my_course.py --date 2026-12-16
  python3 my_course.py --teacher 贾骏超   # 看别人
  python3 my_course.py --week           # 看整周
"""


import argparse
import datetime as dt
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pageq as Q  # noqa: E402

from playwright.sync_api import sync_playwright  # noqa: E402

CLICK_JS = """(nm)=>{const e=[...document.querySelectorAll('*')]
  .filter(x=>x.children.length===0 && x.textContent.trim()===nm);
  if(!e.length) return 0; e[0].click(); return 1;}"""


def open_course(pg, retries=5):
    for _ in range(retries):
        pg.goto(Q.BASE + "/front/pc/arrange.html#/app", wait_until="commit")
        Q.wait_settle(pg, timeout_ms=12000)
        for _ in range(15):            # 有字就走，不再固定再睡 3 秒
            if len(pg.inner_text("body")) > 200:
                return True
            pg.wait_for_timeout(200)
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--school", default="", help="机构名关键字，给了就重新登录并切过去")
    ap.add_argument("--date", default="", help="哪天，默认今天")
    ap.add_argument("--teacher", default="", help="看谁，默认当前登录人")
    ap.add_argument("--week", action="store_true", help="看整周")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    day = dt.date.today() if not a.date else dt.date.fromisoformat(a.date)

    acct_file = (os.environ.get("TXQ_ACCT")
                 or next((c for c in Q.ACCT_CANDIDATES if os.path.exists(c)), ""))
    acct = json.load(open(acct_file)) if acct_file and os.path.exists(acct_file) else None

    sp = Q.session_path()
    urls = []
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        ctx = b.new_context(viewport={"width": 1600, "height": 1000},
                            storage_state=sp if os.path.exists(sp) and not a.school else None)
        pg = ctx.new_page()
        pg.on("dialog", lambda d: d.dismiss())
        pg.on("request", lambda r: urls.append(r.url) if "teacherCourses" in r.url else None)

        if a.school:
            if not acct:
                sys.exit("切机构要重新登录，没找到账号文件：--acct 或 TXQ_ACCT")
            Q.login(pg, acct, a.school)
            ctx.storage_state(path=sp)
            try:
                os.chmod(sp, 0o600)
            except Exception:
                pass
        elif not Q.try_reuse(pg, sp):
            if not acct:
                sys.exit("登录态失效且没有账号文件，先跑 pageq --manual 登录一次")
            Q.login(pg, acct, "")
            ctx.storage_state(path=sp)

        tok = pg.evaluate("()=>localStorage.getItem('token')||''")
        me = pg.evaluate("""async(t)=>{const r=await fetch('/api/system/user/detail/info',
            {headers:{Authorization:t}});const j=await r.json();const d=j.data||{};
            return {id:d.userId, name:d.fullName||'', org:d.orgName||''};}""", tok)
        if a.teacher:                       # 按姓名换成别人的 userId
            uid = pg.evaluate("""async([t,nm])=>{const r=await fetch('/api/system/addressbook/staff/page?page=1&rows=200&name='+encodeURIComponent(nm),{headers:{Authorization:t}});
                try{const j=await r.json();const rows=(j.data&&j.data.rows)||j.data||[];
                const hit=rows.find(x=>(x.name||x.fullName||'')===nm);return hit?(hit.userId||hit.id):null}catch(e){return null}}""",
                [tok, a.teacher])
            me["id"] = uid or me["id"]
            me["name"] = a.teacher
        if not me.get("id"):
            sys.exit("取不到当前登录人信息（登录态可能被顶掉了），加 --school 重新登录一次")

        if not open_course(pg):
            sys.exit("课表页一直白屏（平台在限流），过一会儿再试")
        pg.evaluate(CLICK_JS, "老师课表")     # 触发页面自己发 teacherCourses 请求，借它的参数
        _dl = time.time() + 8                  # 一收到请求就走，不再死等固定 6 秒
        while not urls and time.time() < _dl:
            pg.wait_for_timeout(200)

        if not urls:
            sys.exit("没等到课表接口请求，页面可能还没渲染好，重跑一次")
        url = re.sub(r"userId=\d+", "userId=%d" % int(me["id"]), urls[0])
        res = pg.evaluate("""async([u,t])=>{const r=await fetch(u,{headers:{Authorization:t}});
            return await r.text()}""", [url, tok])
        data = (json.loads(res) or {}).get("data") or []
        b.close()

    if a.week:
        rows = data
    else:
        rows = [c for c in data if c.get("date") == day.isoformat()]
    rows.sort(key=lambda c: (c.get("date", ""), c.get("startTime", ""), c.get("className", "")))

    if a.json:
        print(json.dumps({"org": me.get("org"), "teacher": me.get("name"),
                          "date": day.isoformat(), "count": len(rows), "rows": rows},
                         ensure_ascii=False))
        return 0

    print(f'== 机构：{me.get("org") or "未识别"}　课表：{me.get("name")}　'
          f'{"本周" if a.week else day}　共 {len(rows)} 节')
    if not rows:
        print("   没有课")
    cur = ""
    for c in rows:
        if a.week and c.get("date") != cur:
            cur = c.get("date", "")
            print(f'-- {cur}')
        print(f'   第{c.get("lessonNum")}节 {c.get("startTime","")[:5]}-{c.get("endTime","")[:5]}'
              f'　{c.get("courseName")}　{c.get("className")}（{c.get("gradeName")}）')
    return 0


if __name__ == "__main__":
    sys.exit(main())