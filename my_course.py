#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""我的课表：进「智慧课表」→ 切「老师课表」→ 只读今天那一列。
用法：
  python3 my_course.py                      # 用当前登录态，账号本人的课表
  python3 my_course.py --school 钉软         # 重新登录并切到指定机构
  python3 my_course.py --date 2026-12-16     # 看别的日期
"""
import argparse
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pageq as Q  # noqa: E402

from playwright.sync_api import sync_playwright  # noqa: E402

CLICK_JS = """(nm)=>{const e=[...document.querySelectorAll('*')]
  .filter(x=>x.children.length===0 && x.textContent.trim()===nm);
  if(!e.length) return 0; e[0].click(); return 1;}"""

# 课表是合并单元格的表格，按列号取会错位；改成按「坐标」对：卡片落在哪一天的列、哪一节的横行
GRID_JS = """()=>{
  const leaf = e => e.children.length === 0 || [...e.children].every(c => !c.children.length);
  const all = [...document.querySelectorAll('*')];
  const box = e => e.getBoundingClientRect();
  const days = all.filter(e => leaf(e) && /^周[一二三四五六日]\s*\(\d+\/\d+\)$/.test(e.textContent.trim()))
                  .map(e => ({txt: e.textContent.trim(), ...box(e)}));
  const slots = all.filter(e => leaf(e) && /^第[一二三四五六七八九十]+节$/.test(e.textContent.trim()))
                   .map(e => ({txt: e.textContent.trim(), ...box(e)}));
  const cards = all.filter(e => {
      const t = e.textContent.replace(/\s+/g, '');
      return /^(必修课|选修课)/.test(t) && t.length < 90;
    }).map(e => ({txt: e.textContent.replace(/\s+/g, ' ').trim(), ...box(e)}))
     .filter(c => c.width > 40 && c.height > 20);
  const out = [];
  for (const c of cards) {
    const cx = c.x + c.width / 2, cy = c.y + c.height / 2;
    const d = days.find(d => cx >= d.x - 2 && cx <= d.x + d.width + 2);
    if (!d) continue;
    const s = slots.filter(s => cy >= s.y - 4).sort((a, b) => b.y - a.y)[0];
    out.push({day: d.txt, slot: s ? s.txt : '', txt: c.txt});
  }
  const dedup = [], seen = new Set();
  for (const o of out) { const k = o.day + '|' + o.slot + '|' + o.txt;
    if (!seen.has(k)) { seen.add(k); dedup.push(o); } }
  return dedup;
}"""


def open_course(pg, retries=6):
    """打开课表页；平台偶发白屏，白屏就重开一次。"""
    for i in range(retries):
        pg.goto(Q.BASE + "/front/pc/arrange.html#/app", wait_until="commit")
        Q.wait_settle(pg, timeout_ms=12000)
        if len(pg.inner_text("body")) > 200:
            return True
        pg.wait_for_timeout(3000)
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--school", default="", help="机构名关键字，给了就重新登录并切过去")
    ap.add_argument("--date", default="", help="看哪天的课，默认今天")
    ap.add_argument("--out", default="", help="截图目录")
    ap.add_argument("--teacher", default="", help="看哪位老师的课表，默认当前登录人")
    a = ap.parse_args()

    day = dt.date.today() if not a.date else dt.date.fromisoformat(a.date)
    md = f"{day.month}/{day.day}"

    acct_file = (os.environ.get("TXQ_ACCT")
                 or next((c for c in Q.ACCT_CANDIDATES if os.path.exists(c)), ""))
    acct = json.load(open(acct_file)) if acct_file and os.path.exists(acct_file) else None

    out = a.out or os.path.join(os.path.expanduser("~/.local/share/tongxin-pageq"), "shots")
    os.makedirs(out, exist_ok=True)

    sp = Q.session_path()
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        ctx = b.new_context(viewport={"width": 1600, "height": 1000},
                            device_scale_factor=2,
                            storage_state=sp if os.path.exists(sp) and not a.school else None)
        pg = ctx.new_page()
        pg.on("dialog", lambda d: d.dismiss())

        if a.school:
            if not acct:
                sys.exit("要切机构得重新登录，但没找到账号文件：用 --acct 或环境变量 TXQ_ACCT 指定")
            Q.login(pg, acct, a.school)
            os.makedirs(os.path.dirname(sp), exist_ok=True)
            ctx.storage_state(path=sp)
            try:
                os.chmod(sp, 0o600)
            except Exception:
                pass
            who = f"已切到机构「{a.school}」"
        else:
            if not Q.try_reuse(pg, sp):
                if not acct:
                    sys.exit("登录态失效且没有账号文件，先跑 pageq --manual 登录一次")
                Q.login(pg, acct, "")
                ctx.storage_state(path=sp)
            who = "用已存的登录态"

        print(f"== {who}")
        if not open_course(pg):
            print("!! 课表页一直白屏（平台在限流），过一会儿再试")
            b.close()
            return 2

        # 当前登录人（"我的"是谁）：token 在 localStorage 里，接口要带 Authorization
        me, org = a.teacher, ""
        try:
            info = pg.evaluate("""async()=>{const t=localStorage.getItem('token')||'';
                const r=await fetch('/api/system/user/detail/info',{headers:{Authorization:t}});
                const j=await r.json();const d=j.data||{};
                return {name:d.fullName||d.userName||'', org:d.orgName||''};}""")
            me = me or info.get("name", "")
            org = info.get("org", "")
        except Exception:
            pass
        if me:
            # 左侧教师树默认只展开一个学科，先按姓名搜出来
            try:
                box = pg.query_selector("input[placeholder*='姓名']")
                if box:
                    box.fill(me)
                    pg.wait_for_timeout(2500)
            except Exception:
                pass
        if me and not pg.evaluate(CLICK_JS, me):
            print(f"!! 左侧教师列表里没找到「{me}」")
        pg.wait_for_timeout(1500)
        school = ""
        if not pg.evaluate(CLICK_JS, "老师课表"):
            print("!! 没找到「老师课表」页签，页面结构可能变了")
            b.close()
            return 2
        pg.wait_for_timeout(7000)          # 等课程卡片加载
        body = pg.inner_text("body")
        school = Q.school_of(Q.clean(body))
        cards = pg.evaluate(GRID_JS)

        today_tag = next((c["day"] for c in cards if f"({md})" in c["day"]), "")
        if not today_tag:
            today_tag = f"({md})"

        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        shot = os.path.join(out, f"我的课表-{stamp}.png")
        try:
            pg.screenshot(path=shot, full_page=True)
        except Exception:
            shot = ""

        got = [(c["slot"], c["txt"]) for c in cards if f"({md})" in c["day"]]

        print(f"== 机构：{org or '未识别'}　校区：{school or '未识别'}　课表：{me or '默认'}　日期：{day}")
        if not got:
            print("== 今天没有课（页面这一列是空的）")
        else:
            for slot, cell in got:
                print(f"  {slot}　{cell}")
        if shot:
            print("== 截图：", shot)
        b.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())