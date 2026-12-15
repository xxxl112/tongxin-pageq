#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""页面取数：登录同心共育 → 进应用页面 → 截图 + 抽页面文字。只读，不构造接口请求。

  ./pageq.py --app 值周管理                # 一个应用
  ./pageq.py --app 值周管理 考勤 宿舍管理   # 多个应用：只登录一次，依次出图（快很多）
  ./pageq.py --app 点评 --school 某某学校   # 不写 --school 就进账号下的第一个机构
  ./pageq.py --url "wy.html?type=wy#/wy" --name 五育综合评价
  ./pageq.py --list                       # 看有哪些应用名可用
  ./pageq.py --app 值周管理 --json         # 机读结果（给脚本/助手用）

依赖：python3 + playwright（pip3 install playwright && python3 -m playwright install chromium）
账号：默认找 ~/txgy/chats/2026-11-26/new-chat-1/tongxin/config/account.json（含 site/user/password），
      换位置用 --acct 指过去，或设环境变量 TXQ_ACCT。
"""
import argparse
import datetime as dt
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROUTE_FILE = os.path.join(HERE, "routes.json")
BASE = "https://secp.zj-caiyu.com"
ACCT_CANDIDATES = (
    os.path.expanduser("~/txgy/chats/2026-11-26/new-chat-1/tongxin/config/account.json"),
    os.path.expanduser("~/Doubao/chats/2026-11-26/new-chat-1/tongxin/config/account.json"),
)
# 页面报错的关键词：命中就当这次取数失败，别把错误页当数据交货
BAD_WORDS = ("404", "无权限", "没有权限", "无权访问", "页面不存在", "登录已过期",
             "系统错误", "服务器错误", "该页面无法访问", "应用不存在", "页面走丢了")
# 抽正文：先挑最大的内容容器，再只摘掉里面「短小的」导航块。
# 不能一上来就把 nav/aside/header 全删——有些应用整个版式就架在 aside/header 上，全删会把数据一起删掉。
CHROME_JS = r"""
() => {
  const body = document.body;
  if (!body) return '';
  const total = (body.innerText || '').length;
  const kill = ['nav','aside','header','footer',
    '.el-aside','.el-header','.el-menu','.el-submenu','.el-menu--vertical',
    '[class*="sidebar"]','[class*="breadcrumb"]','[class*="nav-bar"]','[class*="navbar"]',
    '[class*="top-bar"]','[class*="tabbar"]','[class*="tab-bar"]'];

  // 找最大的内容容器
  const cands = [...document.querySelectorAll('main,[role="main"],.el-main,.app-main,.main,.content,.page,body > *')];
  let best = null, bestLen = 0;
  for (const c of cands) {
    const n = (c.innerText || '').length;
    if (n > bestLen) { bestLen = n; best = c; }
  }
  const root = (best && bestLen > total * 0.4) ? best : body;

  // 只在「相对短」的时候摘掉导航块，长的那块可能是内容本身
  root.querySelectorAll(kill.join(',')).forEach(n => {
    const nLen = (n.innerText || '').length;
    if (bestLen > 0 && nLen < bestLen * 0.25) n.remove();
  });
  return root.innerText || '';
}
"""
IFRAME_JS = r"""
() => {
  const out = [];
  document.querySelectorAll('iframe').forEach(f => {
    try { const d = f.contentDocument; if (d && d.body) out.push(d.body.innerText); } catch (e) {}
  });
  return out.join('\n');
}
"""


def find_acct(cli):
    if cli and os.path.exists(cli):
        return cli
    env = os.environ.get("TXQ_ACCT")
    if env and os.path.exists(env):
        return env
    for c in ACCT_CANDIDATES:
        if os.path.exists(c):
            return c
    sys.exit("找不到账号文件：用 --acct 指定（内容形如 {\"user\":\"...\",\"password\":\"...\"}）")


def routes():
    if not os.path.exists(ROUTE_FILE):
        return {}
    return json.load(open(ROUTE_FILE)).get("apps") or {}


def route_of(name):
    m = routes()
    v = m.get(name) or next((m[k] for k in m if name and name in k), None)
    return (v or {}).get("url")


def clean(text):
    lines = [re.sub(r"\s+", " ", x).strip() for x in text.splitlines()]
    return [x for x in lines if x]


def login(page, acct, school):
    """登录并（可选）切学校。平台是两步：先账号密码，再选机构。按状态等，不靠固定睡眠。"""
    page.goto(BASE + "/front/pc/sign-in", wait_until="domcontentloaded")
    page.wait_for_selector("input", timeout=15000)
    ins = page.query_selector_all("input")
    if len(ins) < 2:
        sys.exit("登录页表单没出来，站点可能改版")
    ins[0].fill(acct["user"])
    ins[1].fill(acct["password"])
    page.query_selector("text=立即登录").click()

    # 第二步：机构选择列表出现（登录成功的标志），或直接跳走进系统
    picked = False
    for _ in range(40):                      # 最多等 20 秒
        page.wait_for_timeout(500)
        if "sign-in" not in page.url:
            break
        try:
            if page.query_selector("text=选择机构"):
                picked = True
                break
        except Exception:
            pass
    else:
        hint = ""
        try:
            hinted = [t for t in page.inner_text("body").splitlines()
                      if any(k in t for k in ("密码错误", "账号不存在", "验证", "频繁", "锁定"))]
            hint = "；页面提示：" + " / ".join(hinted[:2]) if hinted else ""
        except Exception:
            pass
        sys.exit("登录没进去：检查账号密码，或被风控拦了" + hint)

    if picked:
        items = page.query_selector_all(".org-item")
        el = None
        if school:
            for it in items:
                if school in (it.inner_text() or ""):
                    el = it
                    break
            if not el:
                names = "、".join((it.inner_text() or "").strip() for it in items[:6])
                sys.exit(f'机构列表里没有「{school}」。可选的：{names}；不指定 --school 则进第一个')
        elif items:
            el = items[0]
            print(f"== 没指定 --school，进第一个机构（{len(items)} 个可选）", file=sys.stderr)
        if el is not None:
            el.click()

    # 进系统：等离开登录页且主界面有内容
    for _ in range(60):                      # 最多等 30 秒
        page.wait_for_timeout(500)
        if "sign-in" in page.url:
            continue
        try:
            if len(page.inner_text("body")) > 300:
                break
        except Exception:
            pass
    else:
        sys.exit("登录后没进到主界面（超时）")


def session_path():
    return os.environ.get("TXQ_SESSION") or os.path.expanduser(
        "~/.local/share/tongxin-pageq/session.json")


def try_reuse(page):
    """用存下的登录态试进首页：没被弹回登录页就算还有效。"""
    try:
        page.goto(BASE + "/front/pc/home", wait_until="domcontentloaded", timeout=25000)
        page.wait_for_timeout(1500)
        if "sign-in" in page.url:
            return False
        return len(page.inner_text("body")) > 200
    except Exception:
        return False


def manual_login(page):
    """有头浏览器里人工登录（扫码/输密码都行），登录进去后自动继续。"""
    page.goto(BASE + "/front/pc/sign-in", wait_until="domcontentloaded")
    print("== 浏览器已打开：请扫码或输密码登录，并选好学校；进到主界面后脚本自动继续（最多等 5 分钟）",
          file=sys.stderr)
    for _ in range(300):
        page.wait_for_timeout(1000)
        try:
            if "sign-in" not in page.url and len(page.inner_text("body")) > 200:
                return
        except Exception:
            pass
    sys.exit("等人工登录超时（5 分钟）")


def school_of(lines):
    """从原始页面文字里认当前学校。排除菜单词（学校大脑、XX管理）。"""
    for x in lines[:40]:
        if len(x) > 30:
            continue
        if not any(k in x for k in ("学校", "中学", "小学", "幼儿园", "校区")):
            continue
        if any(k in x for k in ("大脑", "管理", "设置", "平台", "首页", "返回", "选择机构")):
            continue
        return x
    return ""


def wait_settle(page, timeout_ms=12000, quiet=2):
    """等页面「不再变化」：连续几次采样文字长度一样就算稳定。
    比固定睡眠准：慢页面（表格/图表后到）能等到，快页面也不会白等。
    """
    last, same, waited = -1, 0, 0
    while waited < timeout_ms:
        try:
            n = len(page.inner_text("body"))
        except Exception:
            n = 0
        if n == last and n > 100:
            same += 1
        else:
            same = 0
        last = n
        if same >= quiet:
            return n
        page.wait_for_timeout(700)
        waited += 700
    return last


def grab(page, url, name, out, shot_dir, keep_menu=False, fallback_school=""):
    page.goto(BASE + "/front/pc/" + url, wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("domcontentloaded", timeout=8000)
    except Exception:
        pass
    wait_settle(page)
    # 滚动触发懒加载
    for _ in range(2):
        page.mouse.wheel(0, 900)
        page.wait_for_timeout(500)
    page.mouse.wheel(0, -4000)
    page.wait_for_timeout(400)

    shot = os.path.join(shot_dir, f"{name}-{out}.png")
    try:
        page.screenshot(path=shot, full_page=True)
    except Exception:
        page.screenshot(path=shot)
    raw = page.inner_text("body")
    if len(raw) < 300:
        try:
            extra = page.evaluate(IFRAME_JS)
            if extra:
                raw += "\n" + extra
        except Exception:
            pass
    raw_lines = clean(raw)
    school = school_of(raw_lines)
    body = raw if keep_menu else (page.evaluate(CHROME_JS) or raw)
    lines = clean(body)

    # 只读到菜单、正文没出来：多等一会儿再看一眼（慢接口/慢表格常见）
    if len("".join(lines)) < 60:
        page.wait_for_timeout(3000)
        try:
            page.wait_for_load_state("networkidle", timeout=3000)
        except Exception:
            pass
        raw2 = page.inner_text("body")
        body2 = raw2 if keep_menu else (page.evaluate(CHROME_JS) or raw2)
        lines2 = clean(body2)
        if len(lines2) > len(lines):
            lines = lines2
            raw_lines = clean(raw2)
            school = school or school_of(raw_lines)
            try:
                page.screenshot(path=shot, full_page=True)
            except Exception:
                pass

    # 被踢回首页/别的应用时留个记号（路由文件名没出现在地址里）
    route_file = url.split("#")[0].split("?")[0]
    expect = os.path.basename(route_file)
    landed = page.url.split("#")[0]
    if expect and expect not in landed:
        lines = [f"!! 可能被跳转：期望 {expect}，实际停在 {landed}"] + lines
    txt = shot[:-4] + ".txt"
    head = [f"# 应用：{name}",
            f"# 学校：{school or fallback_school or '未识别（看截图确认）'}",
            f"# 时间：{dt.datetime.now():%Y-%m-%d %H:%M:%S}",
            f"# 地址：{url}", ""]
    open(txt, "w").write("\n".join(head + lines))
    return shot, txt, lines, school or fallback_school, len("".join(lines))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", nargs="*", default=[], help="应用名，可给多个：只登录一次")
    ap.add_argument("--url", default="")
    ap.add_argument("--name", default="")
    ap.add_argument("--school", default="")
    ap.add_argument("--acct", default="")
    ap.add_argument("--out", default=os.path.join(HERE, "shots"))
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--version", action="store_true", help="看本机装的是哪一版")
    ap.add_argument("--json", action="store_true", help="输出机读 JSON（最后一个参数）")
    ap.add_argument("--keep-menu", action="store_true", help="保留左侧菜单/顶栏文字")
    ap.add_argument("--relogin", action="store_true", help="忽略已存的登录态，重新登录一次")
    ap.add_argument("--manual", action="store_true", help="开可见浏览器人工登录（扫码也行），成功后记住登录态")
    a = ap.parse_args()

    if a.version:
        p = os.path.join(HERE, "VERSION")
        v = open(p).read().strip() if os.path.exists(p) else ""
        print(f"tongxin-pageq {v or '未知'}")
        return

    if a.list:
        for k in sorted(routes()):
            print(k)
        return

    jobs = [(n, route_of(n), n) for n in a.app]
    if a.url:
        jobs.append((a.name or "page", a.url, a.name or "page"))
    if not jobs:
        sys.exit("缺参数：--app 应用名（--list 看名字）或 --url 路由")

    todo, skipped = [], []
    for name, url, _ in jobs:
        if not url:
            skipped.append({"app": name, "status": "no-route", "msg": "routes.json 里没有这个应用"})
            continue
        if url.startswith("http"):
            skipped.append({"app": name, "status": "external", "msg": f"外部平台，本域读不到：{url}"})
            continue
        todo.append((name, url))

    for s in skipped:
        print(f'!! {s["app"]}：{s["msg"]}', file=sys.stderr)
    if not todo:
        if a.json:
            print(json.dumps(skipped, ensure_ascii=False))
        sys.exit(0 if not skipped else 2)

    try:
        from playwright.sync_api import sync_playwright
    except ModuleNotFoundError:
        sys.exit("缺 playwright：pip3 install playwright && python3 -m playwright install chromium")

    # 账号文件：走 --manual（人工/扫码登录）时可以不填，留空也行
    acct = {"user": "", "password": ""}
    acct_file = (a.acct or os.environ.get("TXQ_ACCT")
                 or next((c for c in ACCT_CANDIDATES if os.path.exists(c)), ""))
    if acct_file and os.path.exists(acct_file):
        acct = json.load(open(acct_file))
    elif not a.manual:
        find_acct(a.acct)          # 没有账号文件且不是人工登录：按原样报错退出
    os.makedirs(a.out, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    results = []

    sp = session_path()
    have_state = os.path.exists(sp) and not a.relogin

    with sync_playwright() as p:
        b = p.chromium.launch(headless=not a.manual)
        # 人工登录（--manual）用 dsf=1、窄一点的窗口：dsf=2 时扫码页的二维码会被
        # 一块白色矩形压掉上半部分，扫不出来。取数截图仍用 dsf=2 保证清晰度。
        dsf = 1 if a.manual else 2
        vw, vh = (1280, 860) if a.manual else (1600, 1000)
        ctx = b.new_context(viewport={"width": vw, "height": vh}, device_scale_factor=dsf,
                            storage_state=sp if have_state else None)
        pg = ctx.new_page()
        pg.on("dialog", lambda d: d.dismiss())
        t0 = dt.datetime.now()
        reused = bool(have_state) and (not a.manual) and try_reuse(pg)
        if reused:
            how = "复用已存的登录态"
        else:
            if a.manual:
                manual_login(pg)
                how = "人工登录（已扫码/输密码）"
            else:
                login(pg, acct, a.school)
                how = "账号密码登录"
            os.makedirs(os.path.dirname(sp), exist_ok=True)
            ctx.storage_state(path=sp)
            try:
                os.chmod(sp, 0o600)
            except Exception:
                pass
        login_secs = round((dt.datetime.now() - t0).total_seconds(), 1)
        base_school = school_of(clean(pg.inner_text("body")))
        if not a.json:
            print(f"== 登录方式：{how}（{login_secs}s）")

        out_tag = stamp if len(todo) == 1 else f"{stamp}-{len(todo)}个"
        last_school = base_school
        for i, (name, url) in enumerate(todo, 1):
            t1 = dt.datetime.now()
            shot, txt, lines, school, chars = grab(pg, url, name, out_tag, a.out, a.keep_menu, last_school)
            secs = round((dt.datetime.now() - t1).total_seconds(), 1)
            school = school or last_school
            last_school = school
            hit = [w for w in BAD_WORDS if w in "\n".join(lines[:60])]
            redirect = any(x.startswith("!! 可能被跳转") for x in lines[:1])
            status = "bad" if hit else ("redirect" if redirect else ("thin" if chars < 40 else "ok"))
            r = {"app": name, "status": status, "lines": len(lines), "chars": chars, "secs": secs,
                 "school": school, "png": shot, "txt": txt, "flags": hit}
            results.append(r)
            if a.school and r["school"] and a.school not in r["school"]:
                print(f'!! {name}：想切「{a.school}」，页面显示「{r["school"]}」', file=sys.stderr)
            if not a.json:
                mark = {"ok": "OK ", "thin": "~~ "}.get(status, "!! ")
                print(f"{mark}[{i}/{len(todo)}] {name}  {secs}s  {len(lines)}行/{chars}字  学校：{r['school'] or '未识别'}")
                print("     页面顶部：", " / ".join(lines[:3]) if lines else "（空）")
                print("     截图：", shot)
                if hit:
                    print("     !! 命中错误词：", ",".join(hit))
                if redirect:
                    print("     !! 页面被跳转，这张可能不是这个应用，看一眼截图")
                if status == "thin":
                    print("     ~~ 正文很少：这账号可能没数据，或数据在图表/画布里，以截图为准")
        b.close()

    if a.json:
        print(json.dumps({"version": open(os.path.join(HERE, "VERSION")).read().strip()
                          if os.path.exists(os.path.join(HERE, "VERSION")) else "",
                          "login_secs": login_secs, "login_how": how,
                          "results": results, "skipped": skipped}, ensure_ascii=False))
    else:
        print(f"--- 登录 {login_secs}s（{how}），共 {len(results)} 个页面")
    bad = [r for r in results if r["status"] in ("bad", "redirect")]
    thin = [r for r in results if r["status"] == "thin"]
    if not a.json and thin:
        print(f"--- 正文过少（需人工看一眼）：{'、'.join(r['app'] for r in thin)}")
    if bad or skipped:
        sys.exit(2)


if __name__ == "__main__":
    main()