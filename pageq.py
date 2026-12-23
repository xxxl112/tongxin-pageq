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
import contextlib
import hashlib
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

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



# ---------- 常用流程 / 查询日志 ----------
import atexit
import time as _time

LOG_CTX = {}
QUERY_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "queries.jsonl")

try:                      # 本地模型接线（可选）：没装或没起 ollama 时退回纯关键词
    import llm as _llm
except Exception:
    _llm = None


def load_flows():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "flows.json")
    if not os.path.exists(p):
        return {}
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return {}


HOWTO_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "howto.json")
OP_WORDS = ("怎么", "如何", "怎样", "在哪", "哪里", "步骤", "入口", "教程", "操作",
            "设置", "添加", "新增", "修改", "删除", "导入", "导出", "发布", "发起",
            "配置", "开通", "申请", "流程", "方法")


def load_howto():
    if not os.path.exists(HOWTO_FILE):
        return []
    try:
        return json.load(open(HOWTO_FILE, encoding="utf-8"))
    except Exception:
        return []


def looks_like_howto(text):
    return any(w in (text or "") for w in OP_WORDS)


def clean_answer(t):
    t = re.sub(r"<[^>]+>", " ", t or "")
    return re.sub(r"\s+", " ", t).strip()


HOWTO_STOP = {"操作", "查看", "设置", "添加", "如何", "怎么", "使用", "管理",
              "学生", "教师", "手机", "pc", "电脑", "功能", "应用", "班级", "学校"}


def pick_howto(howto, text):
    """在操作指引里按关键词打分，返回最贴合的一条（dict）或 None。"""
    if not howto or not text:
        return None
    best, score = None, 0
    for e in howto:
        s = 0
        nm = e.get("name") or ""
        if nm and nm in text:
            s += 10
        for kw in (e.get("keywords") or []):
            if kw and kw in text and kw.lower() not in HOWTO_STOP:
                s += len(kw)
        if e.get("typeName") and e["typeName"] in text:
            s += 2
        if s > score:
            best, score = e, s
    return best if score >= 3 else None


def howto_text(e):
    ans = clean_answer(e.get("answer", ""))
    if ans.startswith("http"):
        lines = [f"指引链接：{ans}"]
        doc = e.get("doc_text", "")
        if doc:
            m = re.search(r"(?:操作路径|操作步骤|功能路径)[^\n]{0,150}", doc)
            if m:
                lines.append(m.group(0).strip())
            lines.append("正文摘要：" + doc.replace("\n", " ")[:260])
        return "\n   ".join(lines)
    return ans


def print_howto(e, extra=""):
    print(f"== 操作指引：{e.get('name','')}（{e.get('typeName','')}）")
    print("   " + howto_text(e) + ((" " + extra) if extra else ""))


def pick_flow(flows, text):
    """按流程名或关键词命中；返回 (名字, 流程定义)。"""
    if not text:
        return "", None
    if text in flows:
        return text, flows[text]
    hits = []
    for name, f in flows.items():
        if name.startswith("_"):
            continue
        for kw in f.get("keywords", []):
            if kw and kw in text:
                hits.append((len(kw), name, f))
    if not hits:
        return "", None
    hits.sort(reverse=True)
    return hits[0][1], hits[0][2]


def _flog(_=None):
    """一条查询记一行，--stats 用它看常见问题和失败率。"""
    if not LOG_CTX.get("ask"):
        return
    try:
        rec = {
            "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "ask": LOG_CTX["ask"],
            "flow": LOG_CTX.get("flow", ""),
            "app": LOG_CTX.get("app", ""),
            "rc": LOG_CTX.get("rc", 0),
            "secs": LOG_CTX.get("secs") or round(
                (_time.time() - LOG_CTX.get("t0", _time.time())), 1),
            "chars": LOG_CTX.get("chars", 0),
            "school": LOG_CTX.get("school", ""),
            "route": LOG_CTX.get("route", ""),
            "llm": LOG_CTX.get("llm", ""),
            "answer": LOG_CTX.get("answer", ""),
        }
        with open(QUERY_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


atexit.register(_flog)


def print_stats():
    if not os.path.exists(QUERY_LOG):
        print("还没有查询记录（先用 pageq --ask \"今日值周数据\" 查几次）")
        return
    rows = []
    for line in open(QUERY_LOG, encoding="utf-8"):
        try:
            rows.append(json.loads(line))
        except Exception:
            pass
    if not rows:
        print("查询日志是空的")
        return
    import collections
    print(f"== 共 {len(rows)} 次查询")
    cnt = collections.Counter(r["ask"] for r in rows)
    print("\n-- 最常问的（按原话）")
    for ask, n in cnt.most_common(10):
        ok = sum(1 for r in rows if r["ask"] == ask and r.get("rc") == 0)
        print(f"  {n:>3} 次  成功 {ok}/{n}  {ask}")
    print("\n-- 命中来源（关键词 / 本地模型 / 没命中）")
    src = collections.Counter()
    for r in rows:
        src[r.get("route") or ("kw" if r.get("flow") else "none")] += 1
    label = {"kw": "关键词", "llm": "本地模型", "named": "--flow 点名", "none": "没命中"}
    for k, n in src.most_common():
        print(f"  {n:>3} 次  {label.get(k, k)}")
    print("\n-- 没命中流程的（该补关键词或加流程）")
    miss = [r["ask"] for r in rows if not r.get("flow")]
    for ask, n in collections.Counter(miss).most_common(10):
        print(f"  {n:>3} 次  {ask}")
    print("\n-- 最慢的（该优化等待）")
    for r in sorted(rows, key=lambda x: -float(x.get("secs") or 0))[:5]:
        print(f"  {r.get('secs')}s  {r['ask']} -> {r.get('app') or r.get('flow')}")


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


def _file_sha1(path):
    """算文件内容 sha1；取不到就返回空串（调用方按“无指纹”放开）。"""
    try:
        h = hashlib.sha1()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return ""


def session_path(school=""):
    base = os.environ.get("TXQ_SESSION")
    if base:
        if not school:
            return base
        root, ext = os.path.splitext(base)
        h = hashlib.sha1(school.encode("utf-8")).hexdigest()[:8]
        return f"{root}-{h}{ext or '.json'}"
    root = os.path.expanduser("~/.local/share/tongxin-pageq")
    if not school:
        return os.path.join(root, "session.json")
    h = hashlib.sha1(school.encode("utf-8")).hexdigest()[:8]
    return os.path.join(root, f"session-{h}.json")


def _state_creds(storage_path):
    """从 storage_state 文件里取 token / orgId / campusId（平台登录态存在 localStorage，不在 cookie）。"""
    try:
        d = json.load(open(storage_path))
        kv = {x.get("name"): x.get("value") for x in (d.get("origins") or [{}])[0].get("localStorage", [])}
        return {"token": kv.get("token") or "", "org_id": kv.get("orgId") or "",
                "campus_id": kv.get("campusId") or ""}
    except Exception:
        return {}


def _probe_token(creds, timeout=3):
    """不启浏览器直接问接口：True=有效 / False=明确失效 / None=说不准（网络等原因）。

    平台 token 约 1 小时过期，过期后页面会弹回登录页。先用一次 0.04~0.3 秒的接口探测
    判掉必然失败的复用，省下一次「打开首页→被踢回登录→再登录」的 1.6 秒空跑。
    """
    token = (creds or {}).get("token") or ""
    if not token:
        return None
    token = token if token.lower().startswith("bearer ") else "bearer " + token
    url = BASE + "/api/system/class/tree"
    req = urllib.request.Request(url, headers={
        "token": token, "orgid": str(creds.get("org_id") or ""),
        "campusid": str(creds.get("campus_id") or ""),
        "Accept": "application/json, text/plain, */*",
        "User-Agent": "tongxin-assistant/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as r:
            raw = json.loads(r.read().decode("utf-8", "ignore"))
        code = raw.get("code") if isinstance(raw, dict) else None
        if code in (0, "0", None):
            return True
        msg = str((raw or {}).get("message") or (raw or {}).get("msg") or "")
        if code in (401, 1001, 4010) or "登录" in msg or "token" in msg.lower():
            return False
        return None
    except urllib.error.HTTPError as e:
        return False if e.code in (401, 403) else None
    except Exception:
        return None


def try_reuse(page, storage_path=None):
    """用存下的登录态试进首页：没有被弹回登录页就算还有效。

    判定顺序（原来的「正文 3 秒内不够 200 字就判失效」会误杀慢首页，导致白登一次）：
      1. 先花 0.09 秒探一次接口：明确 401 → 直接判失效，不开页面空跑；
      2. 打开首页：只要被踢回 sign-in 就是失效（这是唯一确定的失败信号）；
      3. 正文够 200 字就是成功；正文还没出来时，接口说 token 有效就认（页面可能只是个壳）。
    """
    verdict = _probe_token(_state_creds(storage_path)) if storage_path else None
    if verdict is False:
        return False
    try:
        page.goto(BASE + "/front/pc/home", wait_until="domcontentloaded", timeout=20000)
    except Exception:
        return False
    for _ in range(5):                       # 最多再等 2 秒等首屏
        page.wait_for_timeout(400)
        try:
            if "sign-in" in page.url:
                return False
            if len(page.inner_text("body")) > 200:
                return True
        except Exception:
            pass
    return bool(verdict)


@contextlib.contextmanager
def _state_lock(storage_path, timeout=15):
    """同一份登录态同一时间只让一个进程续期，避免并发把轮换后的令牌冲掉。"""
    lock = storage_path + ".lock"
    fp = None
    try:
        fp = open(lock, "a+")
        got = False
        if os.name == "nt":
            try:
                import msvcrt
                t0 = time.time()
                while time.time() - t0 < timeout:
                    try:
                        msvcrt.locking(fp.fileno(), msvcrt.LK_LOCK, 1)
                        got = True
                        break
                    except Exception:
                        time.sleep(0.2)
            except Exception:
                pass
        else:
            try:
                import fcntl
                t0 = time.time()
                while time.time() - t0 < timeout:
                    try:
                        fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        got = True
                        break
                    except OSError:
                        time.sleep(0.2)
            except Exception:
                pass
        yield got
    finally:
        try:
            if fp:
                fp.close()
        except Exception:
            pass


def _write_state_secure(storage_path, data):
    """原子写登录态，落盘即 600，避免「先 644 再 chmod」的裸奔窗口。"""
    tmp = storage_path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, storage_path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass


def refresh_login_state(storage_path):
    """用 refreshToken 换一对新 token 写回登录态，续上就不用重新扫码。

    平台前端自己的续期做法：POST /auth/oauth/refresh（表单 refresh_token、头 noToken）。
    返回新 access_token + 新的 refresh_token（会轮换，必须一起存回，否则链断）。

    并发：整个「读 → 探 → 换 → 写」都在文件锁里做。两个进程同时续期时，后进的那个
    锁内复检会发现 token 已经能用，直接复用，不会拿已作废的旧 refreshToken 再换一次。
    可回退：覆盖前留 .bak（600）；令牌落盘即 600，没有「先 644 再 chmod」的窗口。
    """
    try:
        with _state_lock(storage_path) as locked:
            if locked:
                # 锁内复检：别人可能刚续过
                try:
                    if _probe_token(_state_creds(storage_path)) is True:
                        return True
                except Exception:
                    pass
            d = json.load(open(storage_path))
            origins = d.get("origins") or []
            idx = next((i for i, o in enumerate(origins) if "secp" in (o.get("origin") or "")), None)
            if idx is None:
                return False
            kv = {x.get("name"): x.get("value") for x in origins[idx].get("localStorage", [])}
            rt = kv.get("refreshToken") or ""
            if not rt:
                return False
            body = urllib.parse.urlencode({"refresh_token": rt}).encode()
            req = urllib.request.Request(BASE + "/auth/oauth/refresh", data=body, headers={
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "noToken": "true", "Accept": "application/json, text/plain, */*",
                "User-Agent": "tongxin-assistant/1.0"})
            with urllib.request.urlopen(req, timeout=15,
                                        context=ssl.create_default_context()) as r:
                raw = json.loads(r.read().decode("utf-8", "ignore"))
            if str(raw.get("code")) not in ("0", "None"):
                return False
            data = raw.get("data") or {}
            at, rt2 = data.get("access_token") or "", data.get("refresh_token") or ""
            if not at:
                return False
            tok = "%s %s" % (data.get("token_type") or "bearer", at)
            items = origins[idx]["localStorage"]
            have = {x.get("name") for x in items}
            for k, v in (("token", tok), ("refreshToken", rt2)):
                if not v:
                    continue
                if k in have:
                    for x in items:
                        if x.get("name") == k:
                            x["value"] = v
                else:
                    items.append({"name": k, "value": v})
            try:                        # 覆盖前留一份可回退
                bak = storage_path + ".bak"
                fd = os.open(bak, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(open(storage_path, encoding="utf-8").read())
            except Exception:
                pass
            _write_state_secure(storage_path, d)
            return True
    except Exception:
        return False


def keepalive():
    """定时任务用：把本机所有已存的登录态续一遍，扫一次码之后就不用反复扫。

    只换 token，不打开浏览器、不取数；返回码 0 表示「都还能续」或「没有登录态」，
    1 表示有登录态连续期令牌也失效了（需要人工重扫一次）。
    """
    import glob
    env = os.environ.get("TXQ_SESSION")
    if env:                      # 指定了登录态文件就只续它
        files = [env] if os.path.exists(env) else []
    else:
        root = os.path.dirname(session_path(""))
        files = sorted(glob.glob(os.path.join(root, "session*.json")))
    if not files:
        print("没有已存的登录态，跳过")
        return
    bad, ok, renewed = [], 0, 0
    for f in files:
        creds = _state_creds(f)
        if not creds.get("token"):
            continue
        if _probe_token(creds) is not False:
            ok += 1
            continue
        if refresh_login_state(f):
            renewed += 1
        else:
            bad.append(os.path.basename(f))
    print(f"登录态保活：有效 {ok} 个、续期成功 {renewed} 个、需重扫 {len(bad)} 个"
          + (f"（{', '.join(bad)}）" if bad else ""))
    if bad and (ok + renewed) == 0:      # 全挂了才算失败，单个机构失效只提示
        sys.exit(1)


def precheck_reuse(storage_path):
    """人工登录模式下先无头验一次存的登录态：还能用就不弹窗、不用重新扫码。

    单独开一个无头浏览器验完即关，避免「每次 --manual 都得扫一遍」。
    """
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            ctx = b.new_context(viewport={"width": 1600, "height": 1000},
                                device_scale_factor=1, storage_state=storage_path)
            pg = ctx.new_page()
            pg.on("dialog", lambda d: d.dismiss())
            ok = try_reuse(pg, storage_path)
            if ok:
                try:                      # 顺手回存，token 可能在访问时被轮换
                    ctx.storage_state(path=storage_path)
                    try:
                        os.chmod(storage_path, 0o600)
                    except Exception:
                        pass
                except Exception:
                    pass
            b.close()
            return bool(ok)
    except Exception:
        return False


def _pad_png(path, pad=40):
    """给二维码补白边（静区）。缺图像库就跳过，不影响主流程。"""
    try:
        from PIL import Image
        im = Image.open(path).convert("RGB")
        w, h = im.size
        out = Image.new("RGB", (w + 2 * pad, h + 2 * pad), "white")
        out.paste(im, (pad, pad))
        out.save(path)
        return True
    except Exception:
        pass
    # 跑在精简 venv 里可能没有 PIL：借系统解释器补边（有就做，没有就算了）
    try:
        import shutil
        import subprocess
        code = (
            "import sys\n"
            "from PIL import Image\n"
            "p=sys.argv[1]\n"
            "im=Image.open(p).convert('RGB')\n"
            "w,h=im.size\n"
            "o=Image.new('RGB',(w+2*%d,h+2*%d),'white')\n"
            "o.paste(im,(%d,%d))\n"
            "o.save(p)\n" % (pad, pad, pad, pad)
        )
        for exe in ("python3", "python"):
            p3 = shutil.which(exe)
            if not p3:
                continue
            if subprocess.run([p3, "-c", code, path], capture_output=True,
                              timeout=20).returncode == 0:
                return True
    except Exception:
        pass
    return False


def save_login_qr(page, out=None):
    """等钉钉扫码 iframe 里的二维码排好，单独存一张图，窗口看不清时可扫这张。

    平台把扫码页套在小 iframe 里，白框先出现、二维码后落位；
    窗口尺寸或系统缩放一变就容易只露一角。等尺寸稳定后做元素级截图最稳。
    """
    out = out or os.path.join(os.path.expanduser("~"), "pageq-login-qr.png")
    frame, last, stable = None, None, 0
    for _ in range(40):          # 最多等 16 秒
        frame = None
        for f in page.frames:
            u = (f.url or "").lower()
            if "dtscan" in u or "login.dingtalk" in u:
                frame = f
                break
        if frame is None:
            page.wait_for_timeout(400)
            continue
        info = None
        try:
            info = frame.evaluate(
                "()=>{const d=document.querySelector('#dt-qrcode')||document.querySelector('iframe');"
                "if(!d)return null;const r=d.getBoundingClientRect();"
                "return {w:Math.round(r.width),h:Math.round(r.height)}}")
        except Exception:
            info = None
        if info and info == last:
            stable += 1
            if stable >= 2:      # 连续两次尺寸不变，认为排好了
                break
        else:
            stable = 0
        last = info
        page.wait_for_timeout(400)
    if frame is None:
        return ""
    for sel in ("#dt-qrcode", "iframe[src*='qrcode']", "img[src*='qrcode']"):
        try:
            el = frame.locator(sel).first
            if el.count() == 0:
                continue
            el.screenshot(path=out, timeout=8000)
            _pad_png(out)
            try:
                os.chmod(out, 0o600)     # 登录二维码等同于临时凭据，别让同机其他用户读到
            except Exception:
                pass
            return out
        except Exception:
            continue
    try:
        page.screenshot(path=out)
        _pad_png(out)
        try:
            os.chmod(out, 0o600)
        except Exception:
            pass
        return out
    except Exception:
        return ""


def manual_login(page):
    """有头浏览器里人工登录（扫码/输密码都行），登录进去后自动继续。"""
    page.goto(BASE + "/front/pc/sign-in", wait_until="domcontentloaded")
    # 窗口已按真实尺寸打开（不写死视口）。顺手点出钉钉码并单独存一张图，
    # 窗口里显示不全时用户直接扫这张，避免「只能看到码的一角」。
    qr_png = ""
    try:
        btn = page.query_selector("img[src*='dingtalk']")
        if btn:
            btn.click()
            qr_png = save_login_qr(page)
    except Exception:
        qr_png = ""
    print("== 浏览器已打开：请扫码或输密码登录，并选好学校；进到主界面后脚本自动继续（最多等 5 分钟）",
          file=sys.stderr)
    if qr_png:
        print(f"== 窗口里二维码显示不全，就扫这张图：{qr_png}", file=sys.stderr)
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


WAIT_BUDGET = {   # 按应用收紧等待预算：(总超时 ms, 空壳收口 ms)
    "武岭车闸": (5500, 2500),
    "智慧校车": (5500, 2500),
    "总务柜": (5500, 2500),
}


def wait_settle(page, timeout_ms=9000, quiet=3, step=250, empty_ms=2600, net_state=None):
    """等页面「不再变化」：连续几次采样文字长度一样就算稳定。
    比固定睡眠准：慢页面（表格/图表后到）能等到，快页面也不会白等。

    两个提前收口的判据（都是为了不被个别页面拖到超时）：
      · 6 秒还是空壳（<20 字）——这页自己就没什么内容，别等；
      · 6 秒后只剩小幅抖动（长度变化 ≤3%）——计时器/角标那种，取最后一版就行。
    """
    last, same, soft, last_n, waited, n = "", 0, 0, 0, 0, 0
    while waited < timeout_ms:
        try:
            t = page.inner_text("body")
        except Exception:
            t = ""
        n = len(t)
        # 数字一律抹成 0：页面上的时钟/倒计时/排号会一直变，按字数判定会白等到超时
        sig = re.sub(r"\d+", "0", t)[:20000]
        if sig == last and n >= 20:   # 20 字以下视为还没渲染出来，继续等
            same += 1
        else:
            same = 0
        last = sig
        if last_n and abs(n - last_n) <= max(3, int(last_n * 0.03)):
            soft += 1
        else:
            soft = 0
        last_n = n
        if waited >= empty_ms and n < 20:  # 空壳：等到 empty_ms 还没有字就算了
            return n
        if waited >= 4500 and soft >= 2:   # 4.5 秒后只是小幅抖动，收
            return n
        if same >= quiet:
            return n
        # 网络空闲 + 文字连续两次采样稳定：接口都已返回且页面不再变，提前收口
        if net_state is not None and waited >= 1600 and n >= 20 and same >= 2:
            inflight, last_net = net_state
            if inflight[0] <= 0 and time.time() - last_net[0] >= 1.0:
                return n
        # 空壳且网络已静：不会再有数据进来，早点收，别耗满 empty_ms
        if net_state is not None and waited >= 1800 and n < 20:
            inflight, last_net = net_state
            if inflight[0] <= 0 and time.time() - last_net[0] >= 1.0:
                return n
        page.wait_for_timeout(step)
        waited += step
    return n


def grab(page, url, name, out, shot_dir, keep_menu=False, fallback_school="", scroll=True,
         shot=True, net=False):
    shot_on, net_bucket = shot, None
    if net:
        net_bucket = []
        def _on_resp(r):
            try:
                ct = (r.headers or {}).get("content-type", "")
                if ("json" in ct.lower() and r.request.resource_type in ("xhr", "fetch")
                        and len(net_bucket) < 80):
                    t = r.text()
                    if len(t) > 80:
                        net_bucket.append({"url": r.url, "data": t[:150000]})
            except Exception:
                pass
        page.on("response", _on_resp)
    inflight, last_net = [0], [time.time()]
    def _net_req(r):
        try:
            if r.resource_type in ("xhr", "fetch"):
                inflight[0] += 1
                last_net[0] = time.time()
        except Exception:
            pass
    def _net_done(r):
        try:
            if r.resource_type in ("xhr", "fetch"):
                inflight[0] = max(0, inflight[0] - 1)
                last_net[0] = time.time()
        except Exception:
            pass
    page.on("request", _net_req)
    page.on("requestfinished", _net_done)
    page.on("requestfailed", _net_done)
    # wait_until=commit：HTML 一到就走，后面用「文字不再变」判内容，比等 domcontentloaded 快
    page.goto(BASE + "/front/pc/" + url, wait_until="commit")
    _wt, _we = WAIT_BUDGET.get(name, (9000, 3200))
    wait_settle(page, timeout_ms=_wt, empty_ms=_we, net_state=(inflight, last_net))
    for _ev, _fn in (("request", _net_req), ("requestfinished", _net_done), ("requestfailed", _net_done)):
        try:
            page.remove_listener(_ev, _fn)
        except Exception:
            pass
    # 懒加载：只有页面明显长于视口才滚，滚一次就够（原来固定滚 2 次睡 1.4 秒）
    try:
        need = page.evaluate("() => (document.scrollingElement?document.scrollingElement.scrollHeight:0) "
                             "> window.innerHeight * 1.2")
    except Exception:
        need = False
    if need and scroll:
        page.mouse.wheel(0, 1200)
        page.wait_for_timeout(280)
        page.mouse.wheel(0, -6000)
        page.wait_for_timeout(120)

    shot = os.path.join(shot_dir, f"{name}-{out}.png")
    if shot_on:
        try:
            page.screenshot(path=shot, full_page=True)
        except Exception:
            try:
                page.screenshot(path=shot)
            except Exception:
                shot = ""
    else:
        shot = ""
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

    # 只读到菜单、正文没出来（首屏 JS 分片没下完最常见）：硬重载一次再等，别干等
    if len("".join(lines)) < 60:
        for attempt in range(2):
            try:
                if attempt == 0:
                    page.reload(wait_until="commit")
                else:
                    page.goto(BASE + "/front/pc/" + url, wait_until="commit")
            except Exception:
                pass
            wait_settle(page, timeout_ms=4500, quiet=3, step=300, empty_ms=3500)
            raw2 = page.inner_text("body")
            body2 = raw2 if keep_menu else (page.evaluate(CHROME_JS) or raw2)
            lines2 = clean(body2)
            if len(lines2) > len(lines):
                lines = lines2
                raw_lines = clean(raw2)
                school = school or school_of(raw_lines)
                if shot_on:
                    try:
                        page.screenshot(path=shot, full_page=True)
                    except Exception:
                        pass
            if len("".join(lines)) >= 60:
                break
            if len("".join(lines)) < 20:
                break                          # 空壳：第二遍也读不出东西，别再耗一轮

    # 被踢回首页/别的应用时留个记号（路由文件名没出现在地址里）
    route_file = url.split("#")[0].split("?")[0]
    expect = os.path.basename(route_file)
    landed = page.url.split("#")[0]
    if expect and expect not in landed:
        lines = [f"!! 可能被跳转：期望 {expect}，实际停在 {landed}"] + lines
    txt = (shot[:-4] if shot else os.path.join(shot_dir, f"{name}-{out}")) + ".txt"
    head = [f"# 应用：{name}",
            f"# 学校：{school or fallback_school or '未识别（看截图确认）'}",
            f"# 时间：{dt.datetime.now():%Y-%m-%d %H:%M:%S}",
            f"# 地址：{url}", ""]
    open(txt, "w").write("\n".join(head + lines))
    if net and net_bucket:
        try:
            open(txt[:-4] + ".json", "w", encoding="utf-8").write(
                json.dumps(net_bucket, ensure_ascii=False, indent=1))
        except Exception:
            pass
    return shot, txt, lines, school or fallback_school, len("".join(lines))


def eval_page(page, name, url, out_tag, out_dir, keep_menu, fallback_school, scroll,
              shot=True, net=False):
    """跑一个页面，返回结果 dict。并行/串行都用它。"""
    t1 = dt.datetime.now()
    shot, txt, lines, school, chars = grab(page, url, name, out_tag, out_dir,
                                           keep_menu, fallback_school, scroll, shot, net)
    secs = round((dt.datetime.now() - t1).total_seconds(), 1)
    hit = [w for w in BAD_WORDS if w in "\n".join(lines[:60])]
    redirect = any(x.startswith("!! 可能被跳转") for x in lines[:1])
    status = "bad" if hit else ("redirect" if redirect else ("thin" if chars < 40 else "ok"))
    return {"app": name, "status": status, "lines": len(lines), "chars": chars,
            "secs": secs, "school": school, "png": shot, "txt": txt, "flags": hit,
            "_head": lines[:3]}


def run_worker(idxs, todo, sp, out_dir, keep_menu, scroll, out_tag, fallback_school,
               shot=True, net=False):
    """一个线程 = 一套独立浏览器（复用同一登录态），跑分配到的页面。"""
    from playwright.sync_api import sync_playwright
    got = []
    with sync_playwright() as pw:
        br = pw.chromium.launch(headless=True)
        ctx = br.new_context(viewport={"width": 1600, "height": 1000}, device_scale_factor=2,
                             storage_state=sp)
        pg = ctx.new_page()
        pg.on("dialog", lambda d: d.dismiss())
        for i in idxs:
            name, url = todo[i]
            try:
                r = eval_page(pg, name, url, out_tag, out_dir, keep_menu, fallback_school,
                              scroll, shot, net)
            except Exception as e:
                r = {"app": name, "status": "error", "lines": 0, "chars": 0, "secs": 0,
                     "school": fallback_school, "png": "", "txt": "", "flags": [],
                     "_head": [f"!! 抓取异常：{str(e)[:100]}"]}
            r["school"] = r["school"] or fallback_school
            got.append((i, r))
            pg.wait_for_timeout(250)      # 留点间隔，别把平台打到限流（打热了会连续返回空页）
        br.close()
    return got


# ---------- 版本自检：用户每次使用时顺手看有没有新版 ----------
# 口径：默认开着；同一次结果缓存 6 小时（失败缓存 1 小时），所以正常使用基本不联网、不加时间。
# 关掉：export PAGEQ_CHECK=0；想立刻查一次：pageq --check-update
UPDATE_CHECK_TTL = 6 * 3600
UPDATE_FAIL_TTL = 3600
UPDATE_SOURCES = (
    "https://cdn.jsdelivr.net/gh/xxxl112/tongxin-pageq@main/VERSION",
    "https://raw.githubusercontent.com/xxxl112/tongxin-pageq/main/VERSION",
)
# 两个 CDN 都会缓存（raw 几分钟、jsDelivr 可能几小时），刚发版时它们都会报旧版本。
# 仓库 API 不缓存，用来纠正：只有前两个源拿到的版本都不比本机新时，才多问它一次。
UPDATE_API = "https://api.github.com/repos/xxxl112/tongxin-pageq/contents/VERSION"
UPDATE_CACHE = os.path.join(HERE, ".update-check.json")


def _ver_key(v):
    out = []
    for part in str(v or "").strip().split("."):
        num = ""
        for ch in part:
            if ch.isdigit():
                num += ch
            else:
                break
        out.append(int(num) if num else 0)
    while out and out[-1] == 0:
        out.pop()
    return out


def local_version():
    try:
        return open(os.path.join(HERE, "VERSION"), encoding="utf-8").read().strip()
    except OSError:
        return ""


def _read_update_cache():
    try:
        with open(UPDATE_CACHE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _write_update_cache(d):
    try:
        tmp = UPDATE_CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, UPDATE_CACHE)
    except Exception:
        pass


def fetch_remote_version(timeout=2.0):
    """两个源都问一遍，取较大的那个。
    原因：镜像/CDN 有缓存（raw 几分钟、jsDelivr 可能几小时），只信一个源会把「刚发的新版」看成旧版，
    出现「本机比远端新」的假结论。两个源上限各 2 秒，失败各自跳过。"""
    best = ""
    for u in UPDATE_SOURCES:
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "pageq-update-check"})
            with urllib.request.urlopen(req, timeout=timeout,
                                        context=ssl.create_default_context()) as r:
                v = r.read(64).decode("utf-8", "replace").strip().splitlines()[0].strip()
            if re.fullmatch(r"\d+(\.\d+)*", v) and _ver_key(v) > _ver_key(best):
                best = v
        except Exception:
            continue
    try:
        req = urllib.request.Request(UPDATE_API, headers={
            "User-Agent": "pageq-update-check", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=timeout,
                                    context=ssl.create_default_context()) as r:
            js = json.loads(r.read().decode("utf-8", "replace"))
        import base64 as _b64
        v = _b64.b64decode(js.get("content") or "").decode("utf-8", "replace").strip()
        if re.fullmatch(r"\d+(\.\d+)*", v) and _ver_key(v) > _ver_key(best):
            best = v
    except Exception:
        pass
    return best


def check_update(force=False, quiet=False, ttl=UPDATE_CHECK_TTL):
    """查有没有新版：返回 (本机版本, 远端版本, 是否更新)。网络失败不外抛。"""
    local = local_version()
    cache = _read_update_cache()
    now = time.time()
    remote = str(cache.get("remote") or "")
    ttl_use = int(cache.get("ttl") or ttl)
    fresh = (now - float(cache.get("ts") or 0)) < ttl_use
    if force or not fresh:
        remote2 = fetch_remote_version()
        if remote2:
            remote = remote2
            _write_update_cache({"ts": now, "remote": remote, "local": local, "ttl": ttl})
        else:
            _write_update_cache({"ts": now, "remote": "", "local": local, "ttl": UPDATE_FAIL_TTL})
    newer = bool(remote) and _ver_key(remote) > _ver_key(local)
    if newer and not quiet:
        print(f"！pageq 有新版本 {remote}（本机 {local or '未知'}）："
              f"bash {os.path.join(HERE, 'update.sh')} 更新；不想看这行提示就 export PAGEQ_CHECK=0",
              file=sys.stderr)
    return local, remote, newer


def _schedule_update_notice():
    """正常取数时把自检挂到退出时跑，不占用户等待时间。"""
    if os.environ.get("PAGEQ_CHECK", "1") == "0":
        return

    def _run():
        try:
            check_update()
        except Exception:
            pass

    atexit.register(_run)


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
    ap.add_argument("--keepalive", action="store_true",
                    help="只给已存的登录态续期（用续期令牌换新 token），供定时任务保活，不取数")
    ap.add_argument("--jobs", type=int, default=0,
                    help="并发页数，默认 1（串行）。调大要谨慎：实测 3 路会让大量页面白屏")
    ap.add_argument("--no-scroll", action="store_true", help="不滚页面（知道没懒加载时更快）")
    ap.add_argument("--no-shot", action="store_true", help="不截图，只要文字（最快）")
    ap.add_argument("--net", action="store_true", help="顺手存这页调过的接口 JSON（同名 .json）")
    ap.add_argument("--ask", default="", help="用一句话查：按 flows.json 的关键词命中常用流程")
    ap.add_argument("--no-llm", action="store_true", help="关键词没命中时也不问本地模型（纯关键词模式）")
    ap.add_argument("--llm-model", default="", help="指定本地模型名，默认自动挑（也可用环境变量 PAGEQ_LLM）")
    ap.add_argument("--answer", action="store_true", help="取到页面后，让本地模型只依据页面正文把问题答成一句话")
    ap.add_argument("--flow", default="", help="直接点名流程（--flows 看全部）")
    ap.add_argument("--flows", action="store_true", help="列出固化的常用流程")
    ap.add_argument("--stats", action="store_true", help="看查询记录：最常问什么、哪些没命中、哪步慢")
    ap.add_argument("--howto", default="", help="查操作指引：怎么在系统里做某件事（教育百问知识库）")
    ap.add_argument("--howto-list", action="store_true", help="列出全部操作指引")
    ap.add_argument("--howto-sync", action="store_true", help="重新同步操作指引（从系统「教育百问」抓）")
    ap.add_argument("--check-update", action="store_true",
                    help="现在就查有没有新版（平时每次用完会自动顺手查一次，6 小时内不重复联网）")
    ap.add_argument("--cache", type=int, default=0, metavar="秒",
                    help="这么多秒内取过就直接用上次结果，不再开浏览器（如 --cache 600）")
    a = ap.parse_args()

    if a.check_update:       # 手动查一次，结果直接说清楚
        local, remote, newer = check_update(force=True, quiet=True)
        if not remote:
            print(f"查不到远端版本（本机 {local or '未知'}）：网络不通或站点取不到，稍后再试；不影响取数",
                  file=sys.stderr)
            sys.exit(1)
        if newer:
            print(f"有新版本 {remote}（本机 {local}）：bash {os.path.join(HERE, 'update.sh')} 更新")
            sys.exit(3)
        if _ver_key(local) > _ver_key(remote):
            print(f"本机 {local} 比远端 {remote} 新（本地改动还没发布），无需更新")
        else:
            print(f"已是最新 {local}")
        return

    if not a.json:           # 机读模式不打扰；其余情况退出时顺手自检一次
        _schedule_update_notice()

    if a.keepalive:          # 只续期，不取数
        keepalive()
        return

    if a.stats:
        print_stats()
        return

    if a.howto_sync:
        import subprocess
        sys.exit(subprocess.call([sys.executable, os.path.join(HERE, "howto_sync.py")]))

    howto = load_howto()
    if a.howto_list:
        for i, e in enumerate(howto, 1):
            print(f"{i}\t{e.get('typeName','')}\t{e.get('name','')}")
        return

    if a.howto:
        hit = pick_howto(howto, a.howto)
        if not hit and not a.no_llm and _llm:
            nm = _llm.pick_howto(a.howto, howto, a.llm_model)
            hit = next((e for e in howto if e.get("name") == nm), None)
        if hit:
            print_howto(hit)
            LOG_CTX["ask"] = a.howto
            LOG_CTX["flow"] = "操作指引"
            LOG_CTX["route"] = "howto"
            LOG_CTX["t0"] = _time.time()
            return
        print(f'!! 没找到对应的操作指引：「{a.howto}」。'
              f'用 pageq --howto-list 看现成的，或 pageq --howto-sync 同步「教育百问」\n'
              f'   通用操作路径：PC 端在顶栏搜应用名进入，手机端在「更多」里搜应用名进入；'
              f'页面内的新增/设置一般在右上角。也可在系统「教育百问」里直接搜索。')
        LOG_CTX["ask"] = a.howto
        LOG_CTX["route"] = "howto-miss"
        LOG_CTX["rc"] = 3
        LOG_CTX["t0"] = _time.time()
        return

    flows = load_flows()
    if a.flows:
        for k, v in flows.items():
            if k.startswith("_"):
                continue
            how = v.get("app") or "脚本"
            kw = "、".join(v.get("keywords", [])[:5])
            print(f"{k}\t{how}\t{kw}")
        return

    if a.ask or a.flow:
        how_hit = "named"
        # 操作类问法（怎么/如何/在哪…）先查操作指引，命中就直接给步骤，不去开页面
        if a.ask and not a.flow and howto and looks_like_howto(a.ask):
            h_e = pick_howto(howto, a.ask)
            if not h_e and not a.no_llm and _llm:
                nm = _llm.pick_howto(a.ask, howto, a.llm_model)
                h_e = next((e for e in howto if e.get("name") == nm), None)
            if h_e:
                print_howto(h_e)
                LOG_CTX["ask"] = a.ask
                LOG_CTX["flow"] = "操作指引"
                LOG_CTX["route"] = "howto"
                LOG_CTX["t0"] = _time.time()
                LOG_CTX["rc"] = 0
                app_hint = h_e.get("typeName") or ""
                if app_hint:
                    print(f"   （涉及应用：{app_hint}；要看数据可 pageq --app {app_hint}）")
                return
        if a.flow:
            name, flow = a.flow, flows.get(a.flow)
        else:
            name, flow = pick_flow(flows, a.ask)
            how_hit = "kw"
            if not name and not a.no_llm and _llm:
                t_llm = _time.time()
                got = _llm.pick_flow(a.ask, flows, a.llm_model)
                if got and got in flows:
                    name, flow, how_hit = got, flows[got], "llm"
                    LOG_CTX["llm"] = _llm.pick_model(a.llm_model)
                    print(f"== 关键词没命中，本地模型判断为「{name}」"
                          f"（{_llm.pick_model(a.llm_model)}，{round(_time.time() - t_llm, 2)}s）",
                          file=sys.stderr)
        LOG_CTX["ask"] = a.ask or a.flow
        LOG_CTX["t0"] = _time.time()
        LOG_CTX["flow"] = name or ""
        LOG_CTX["route"] = how_hit
        if not flow:
            LOG_CTX["rc"] = 3
            why = "关键词没命中，且没开本地模型兜底" if a.no_llm else "关键词和本地模型都没挑出来"
            print(f'!! 没命中任何流程：「{a.ask}」（{why}）。'
                  f'可用流程见 pageq --flows；如果是问「怎么做」，用 pageq --howto "问题" 查操作指引')
            return
        if flow.get("cmd"):
            import subprocess
            import time as _t
            cmd = [c.format(python=sys.executable,
                            here=os.path.dirname(os.path.abspath(__file__))) for c in flow["cmd"]]
            t0 = _t.time()
            rc = subprocess.call(cmd)
            LOG_CTX["rc"] = rc
            LOG_CTX["secs"] = round(_t.time() - t0, 1)
            return
        a.app = [flow["app"]]
        if a.cache == 0:                      # 常用流程默认缓存 5 分钟，可用 --cache 覆盖
            a.cache = int(flow.get("cache", 300)) if flow.get("cache", 300) else 300
        LOG_CTX["app"] = flow["app"]
        print(f"== 流程「{name}」→ 应用「{flow['app']}」", file=sys.stderr)

    if a.version:
        p = os.path.join(HERE, "VERSION")
        v = open(p).read().strip() if os.path.exists(p) else ""
        print(f"tongxin-pageq {v or '未知'}")
        return

    if a.list:
        for k in sorted(routes()):
            print(k)
        return

    _t_start = dt.datetime.now()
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

    results = []
    order_names = [n for n, _ in todo]
    sp = session_path(a.school)
    cache_scope = os.path.basename(sp)
    cache_file = os.path.join(a.out, ".cache.json")
    cached = {}
    if a.cache > 0:
        prev = {}
        if os.path.exists(cache_file):
            try:
                prev = json.load(open(cache_file))
            except Exception:
                prev = {}
        now_ts = dt.datetime.now().timestamp()
        keep = []
        for name, url in todo:
            c = prev.get(f"{cache_scope}|{name}")
            # 缓存命中的 txt 落在 shots/ 里（不参与包完整性校验），所以命中时按
            # 写入时记的 sha1 复核一遍内容：对不上就当没缓存，重新开页面取，
            # 避免本地文件被改后把旧/假数据当成实时结果返回。
            fresh = (c and now_ts - c.get("ts", 0) <= a.cache
                     and os.path.exists(c.get("txt", "") or "")
                     and (not c.get("sha1") or c["sha1"] == _file_sha1(c["txt"])))
            if fresh:
                cached[name] = c
            else:
                keep.append((name, url))
        if cached and not a.json:
            print(f"== {len(cached)} 个直接用 {a.cache}s 内的旧结果，不再开浏览器")
        todo = keep
        if not todo:
            for n in order_names:
                c = dict(cached[n]); c["cached"] = True
                results.append(c)
            LOG_CTX["chars"] = sum(x.get("chars", 0) for x in results)
            LOG_CTX["secs"] = round((dt.datetime.now() - _t_start).total_seconds(), 1)
            LOG_CTX["school"] = (results[0].get("school") if results else "") or ""
            if a.json:
                print(json.dumps({"version": (open(os.path.join(HERE, "VERSION")).read().strip() if os.path.exists(os.path.join(HERE, "VERSION")) else ""), "login_secs": 0, "login_how": "缓存命中（未开浏览器）",
                                  "results": results}, ensure_ascii=False))
            else:
                for n in order_names:
                    c = cached[n]
                    print(f"OK [{n}] {c.get('chars',0)}字（缓存）  截图：{c.get('png') or '（无）'}")
            return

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

    sp = session_path(a.school)
    have_state = os.path.exists(sp) and not a.relogin

    # 登录态已过期但续期令牌还在：先自动换新，扫一次码可以长期不用再扫
    if have_state and _probe_token(_state_creds(sp)) is False:
        if refresh_login_state(sp):
            print("== 登录态已过期，已用续期令牌自动换新（不用重新扫码）", file=sys.stderr)
        else:
            print("== 登录态与续期令牌都已失效，需要重新登录一次", file=sys.stderr)

    # --manual 也认历史登录态：缓存还有效就不弹窗、不用重复扫码；要强制重登加 --relogin
    headful = bool(a.manual)
    reuse_ok = False
    if a.manual and have_state:
        reuse_ok = precheck_reuse(sp)
        if reuse_ok:
            headful = False
            print("== 已有登录态仍有效，本次不弹窗、不用扫码（要强制重登加 --relogin）",
                  file=sys.stderr)

    with sync_playwright() as p:
        # 人工登录要弹出看得见的窗口：不写死视口，否则窗口比视口小时页面被整体缩放，
        # 扫码 iframe 里的二维码只露一角。跟随真实窗口最稳，另外再截一张码兜底。
        b = p.chromium.launch(headless=not headful,
                              args=["--start-maximized", "--window-position=0,0"] if headful else [])
        if headful:
            ctx = b.new_context(viewport=None, device_scale_factor=1,
                                storage_state=sp if have_state else None)
        else:
            # 取数截图仍用固定视口 + dsf=2 保证清晰度（无头，不存在窗口缩放问题）
            ctx = b.new_context(viewport={"width": 1600, "height": 1000}, device_scale_factor=2,
                                storage_state=sp if have_state else None)
        pg = ctx.new_page()
        pg.on("dialog", lambda d: d.dismiss())
        if headful:
            # macOS 上 Chromium 不认 --start-maximized，补一次脚本内放大（失败无副作用）
            try:
                pg.evaluate("()=>{try{window.moveTo(0,0);"
                            "window.resizeTo(screen.availWidth,screen.availHeight)}catch(e){}}")
            except Exception:
                pass
        t0 = dt.datetime.now()
        reused = bool(have_state) and (not a.manual or reuse_ok) and try_reuse(pg, sp)
        if reused:
            how = "复用已存的登录态"
            # 复用后页面可能已把 token 轮换掉，回存一次，避免下一轮拿着旧 token 判失效
            try:
                with _state_lock(sp):        # 和保活/续期错开，别把较新的登录态覆盖成旧的
                    ctx.storage_state(path=sp)
                    os.chmod(sp, 0o600)
            except Exception:
                pass
        else:
            if a.manual and not headful:
                sys.exit("缓存的登录态刚刚失效，请加 --relogin 重跑一次（会重新弹窗扫码）")
            if a.manual:
                manual_login(pg)
                how = "人工登录（已扫码/输密码）"
            else:
                login(pg, acct, a.school)
                how = "账号密码登录"
            os.makedirs(os.path.dirname(sp), exist_ok=True)
            try:
                with _state_lock(sp):
                    ctx.storage_state(path=sp)
                    os.chmod(sp, 0o600)
            except Exception:
                pass
        login_secs = round((dt.datetime.now() - t0).total_seconds(), 1)
        base_school = school_of(clean(pg.inner_text("body")))
        if not a.json:
            print(f"== 登录方式：{how}（{login_secs}s）")

        out_tag = stamp if len(todo) == 1 else f"{stamp}-{len(todo)}个"
        last_school = base_school

        # 并发数：默认按页数自动，超过 6 页就并发，最多 4 路；--jobs N 可覆盖
        # 默认串行：这平台并发 3 路就会大量白屏（实测 8 页里 5 页空），省下的时间不值得
        jobs = a.jobs if a.jobs > 0 else 1
        jobs = max(1, min(jobs, len(todo)))

        if jobs == 1:
            got = []
            for i in range(len(todo)):
                name, url = todo[i]
                try:
                    r = eval_page(pg, name, url, out_tag, a.out, a.keep_menu, last_school,
                                  not a.no_scroll, not a.no_shot, a.net)
                except Exception as e:
                    r = {"app": name, "status": "error", "lines": 0, "chars": 0, "secs": 0,
                         "school": last_school, "png": "", "txt": "", "flags": [],
                         "_head": [f"!! 抓取异常：{str(e)[:100]}"]}
                r["school"] = r["school"] or last_school
                last_school = r["school"]
                got.append((i, r))
        else:
            b.close()   # 登录这个浏览器不用了，交给各 worker 各自开（共用同一登录态）
            from concurrent.futures import ThreadPoolExecutor
            chunks = [[] for _ in range(jobs)]
            for i in range(len(todo)):
                chunks[i % jobs].append(i)
            if not a.json:
                print(f"== 并发 {jobs} 路（{len(todo)} 个页面）")
            got = []
            with ThreadPoolExecutor(max_workers=jobs) as ex:
                futs = [ex.submit(run_worker, ch, todo, sp, a.out, a.keep_menu,
                                  not a.no_scroll, out_tag, base_school,
                                  not a.no_shot, a.net)
                        for ch in chunks if ch]
                for f in futs:
                    got.extend(f.result())
            got.sort(key=lambda x: x[0])
            # 并发下偶有 JS 分片没下完的页面（solo 跑就正常）：掐到的串行再补一轮
            # 只补「读到一点但没读全」的（并发抢带宽的典型症状）；
            # 正文 <20 字的多半是页面本身报错（如缺 appId）、补跑也没用，别浪费时间
            weak = [i for i, r in got if r["status"] in ("thin", "error")]
            if weak:
                if not a.json:
                    print(f"== 有 {len(weak)} 个没读到正文，串行补跑一轮")
                with ThreadPoolExecutor(max_workers=1) as _ex1:   # 主线程已在 sync_playwright 里，只能另开线程跑
                    retry = dict(_ex1.submit(run_worker, weak, todo, sp, a.out, a.keep_menu,
                                             not a.no_scroll, out_tag, base_school,
                                             not a.no_shot, a.net).result())
                merged = []
                for i, r in got:
                    r2 = retry.get(i)
                    if r2 and r2.get("chars", 0) > r.get("chars", 0):
                        r = r2
                    merged.append((i, r))
                got = merged

        by = {}
        for _, r in got:
            by[r["app"]] = r
        for n in order_names:
            if n in cached:
                c = dict(cached[n])
                c["cached"] = True
                results.append(c)
            elif n in by:
                results.append(by[n])

        if a.cache > 0:
            try:
                prev = json.load(open(cache_file)) if os.path.exists(cache_file) else {}
            except Exception:
                prev = {}
            for r in results:
                if r.get("cached"):
                    continue
                prev[f"{cache_scope}|{r['app']}"] = {"ts": dt.datetime.now().timestamp(), "png": r["png"],
                                  "txt": r["txt"], "chars": r["chars"], "lines": r["lines"],
                                  "status": r["status"], "school": r["school"],
                                  "flags": r["flags"], "secs": r["secs"], "_head": r["_head"],
                                  "sha1": _file_sha1(r.get("txt"))}
            try:
                open(cache_file, "w", encoding="utf-8").write(json.dumps(prev, ensure_ascii=False))
            except Exception:
                pass

        if not a.json:
            for pos, r in enumerate(results, 1):
                mark = {"ok": "OK ", "thin": "~~ "}.get(r["status"], "!! ")
                print(f"{mark}[{pos}/{len(todo)}] {r['app']}  {r['secs']}s  {r['lines']}行/{r['chars']}字  学校：{r['school'] or '未识别'}")
                print("     页面顶部：", " / ".join(r["_head"]) if r.get("_head") else "（空）")
                print("     截图：", r["png"] or "（无）")
                if r["flags"]:
                    print("     !! 命中错误词：", ",".join(r["flags"]))
                if r["status"] == "redirect":
                    print("     !! 页面被跳转，这张可能不是这个应用，看一眼截图")
                if r["status"] == "thin":
                    print("     ~~ 正文很少：这账号可能没数据，或数据在图表/画布里，以截图为准")
                if r["status"] == "error":
                    print("     !! 抓取失败，重跑一次这个应用")
                if a.school and not r["school"]:
                    print(f"     !! 指定了机构「{a.school}」，但没认出页面校区，看截图确认", file=sys.stderr)
        if a.answer and results:
            r0 = results[0]
            body = ""
            try:
                if r0.get("txt") and os.path.exists(r0["txt"]):
                    body = open(r0["txt"], encoding="utf-8").read()
            except Exception:
                body = ""
            if not _llm:
                print("== --answer 需要本地模型：没找到 llm.py，先 update 一次")
            elif not body.strip():
                print(f"== --answer：{r0['app']} 没读到正文，答不了（看截图）")
            else:
                mname = _llm.pick_model(a.llm_model)
                if not mname:
                    print("== --answer：本机 ollama 没起来或没装模型，跳过")
                else:
                    t_ans = _time.time()
                    txt_ans = _llm.answer(a.ask or a.flow, body, a.llm_model)
                    print(f"== 本地模型读「{r0['app']}」作答（{mname}，"
                          f"{round(_time.time() - t_ans, 1)}s）：")
                    print("   " + ("\n   ".join(txt_ans.splitlines()) if txt_ans else "（没给出回答）"))
                    LOG_CTX["answer"] = txt_ans[:200]
        try:
            b.close()
        except Exception:
            pass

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