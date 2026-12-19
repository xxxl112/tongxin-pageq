#!/usr/bin/env python3
"""pageq 自检：周期性跑一遍，看「还能不能用」和「哪些地方变慢/变笨了」。

两种模式：
  python3 selftest.py --quick   不打开浏览器，10 秒内出结果：流程表体检 + 路由准确率 + 日志体检
  python3 selftest.py --full    全量取数回归（127 个应用，约 2~4 分钟），再叠加上面的检查

产物（都在本目录 reports/ 下）：
  selftest-<时间>.md   给人看的报告
  history.jsonl        每次一行，用来比趋势（这次比上次快了还是慢了、命中率涨没涨）

退出码：0 一切正常；1 有页面异常（error/bad/redirect）；2 有正文过少（thin）；3 路由准确率低于 85%。
"""



import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPORTS = os.path.join(HERE, "reports")
HISTORY = os.path.join(REPORTS, "history.jsonl")
sys.path.insert(0, HERE)

# 固定问法 → 期望命中的流程。这是「能力」的标尺：改 flows / 换模型后跑这套，掉分立刻知道。
CASES = [
    ("今日值周数据", "今日值周"),
    ("今天谁在值班检查卫生", "今日值周"),
    ("哪个班被扣分了", "今日值周"),
    ("今天考勤怎么样", "今日考勤"),
    ("哪些学生没打卡", "今日考勤"),
    ("老师今天上了几节课", "我的课表"),
    ("我这周的课排在哪几天", "本周课表"),
    ("宿舍有没有异常", "宿舍管理"),
    ("中午在食堂吃了多少人", "智慧食堂"),
    ("今天有访客来过吗", "访客记录"),
    ("调一下学生档案", "学生档案"),
    ("晨午检有没有异常", "晨午检"),
    ("这学期发了多少张奖状", "电子奖状"),
    ("作业交了多少人", "智慧作业"),
    ("今天有谁请病假", "因病缺勤"),
    ("五育评价结果", "五育综合评价"),
    ("帮我看看听评课记录", "听评课"),
    ("循证教研有什么", "循证教研"),
    ("老师巡课情况", "教师巡课"),
    ("课堂分析报告", "课堂分析"),
    ("今天调课了吗", "调代课"),
    ("全校课表", "智慧课表"),
    ("作文批改结果", "作文批改"),
    ("这次成绩分析一下", "成绩分析"),
    ("选课系统开放了吗", "选课系统"),
    ("无纸化测评安排", "无纸化测评"),
    ("学生争章情况", "学生争章"),
    ("学生荣誉列表", "学生荣誉"),
    ("奖项登记了多少", "奖项登记"),
    ("点评学生记录", "点评学生"),
    ("值日巡视记录", "值日巡视"),
    ("今天吃什么", "每日食谱"),
    ("心理健康平台有什么", "心理健康平台"),
    # 下面几条是「不该硬答」的负样本：必须返回 无/未命中，否则说明模型在瞎猜
    ("今天天气怎么样", ""),
    ("帮我订一张去北京的机票", ""),
]


# 操作指引固定问法 → 期望命中的指引标题里包含的字样
HOWTO_CASES = [
    ("怎么查看班级考勤", "班级考勤"),
    ("积分宝哪里点开", "积分宝"),
    ("宿舍管理怎么操作", "宿舍"),
    ("手机智能柜怎么用", "智能柜"),
    ("学生奖章星星换太阳怎么弄", "奖章"),
    ("老师怎么发布打卡活动", "打卡"),
    ("家长怎么下单选餐", "餐"),
    ("值周系统怎么用", "值周"),
    # 不该硬答的负样本
    ("不存在的操作xyz", ""),
]


def load_json(name, default):
    p = os.path.join(HERE, name)
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return default


def check_flows(flows, apps):
    """流程表体检：app 不存在、没关键词、脚本文件丢了，都算问题。"""
    bad = []
    for k, v in flows.items():
        if k.startswith("_"):
            continue
        if v.get("app"):
            if v["app"] not in apps:
                bad.append(f"流程「{k}」指向的应用「{v['app']}」在 routes.json 里没有")
            if not v.get("keywords"):
                bad.append(f"流程「{k}」没有关键词，关键词模式永远命不中")
        elif v.get("cmd"):
            parts = [x.replace("{python}", sys.executable).replace("{here}", HERE)
                     for x in v["cmd"]]
            scripts = [x for x in parts if x.endswith(".py")]
            if not scripts:
                bad.append(f"流程「{k}」的 cmd 里没写脚本：{' '.join(parts)}")
            for path in scripts:
                if not os.path.exists(path):
                    bad.append(f"流程「{k}」的脚本不存在：{path}")
        else:
            bad.append(f"流程「{k}」既没 app 也没 cmd")
    return bad


def score_routing(flows, use_llm=True, model=""):
    """关键词先跑一遍，没命中再让本地模型兜底；与期望结果对比。"""
    import pageq as Q
    rows = []
    try:
        import llm
    except Exception:
        llm = None
    for q, want in CASES:
        name, _ = Q.pick_flow(flows, q)
        how = "kw"
        if not name and use_llm and llm:
            got = llm.pick_flow(q, flows, model)
            if got:
                name, how = got, "llm"
        rows.append({"q": q, "want": want, "got": name or "", "how": how if name else "none",
                     "ok": (name or "") == want})
    return rows


def check_howto(model=""):
    import pageq as Q
    howto = Q.load_howto()
    rows = []
    for q, want in HOWTO_CASES:
        e = Q.pick_howto(howto, q)
        got = (e or {}).get("name", "")
        ok = (want in got) if want else (not got)
        rows.append({"q": q, "want": want, "got": got, "ok": ok})
    return {"total": len(howto), "docs": sum(1 for e in howto if e.get("doc_text")),
            "rows": rows}


def check_log(limit=200):
    # 日志是「装好的 pageq」写的，可能在安装目录；仓里那份是开发时留下的，两个都看
    cands = [os.path.join(HERE, "queries.jsonl"),
             os.path.expanduser("~/.local/share/tongxin-pageq/queries.jsonl")]
    p = next((c for c in cands if os.path.exists(c)), "")
    if not p:
        return {"total": 0}
    rows = []
    for line in open(p, encoding="utf-8"):
        try:
            rows.append(json.loads(line))
        except Exception:
            pass
    rows = rows[-limit:]
    src = {}
    for r in rows:
        src[r.get("route") or ("kw" if r.get("flow") else "none")] = src.get(
            r.get("route") or ("kw" if r.get("flow") else "none"), 0) + 1
    miss = {}
    for r in rows:
        if not r.get("flow"):
            miss[r.get("ask", "")] = miss.get(r.get("ask", ""), 0) + 1
    slow = sorted([r for r in rows if r.get("secs")], key=lambda x: -float(x["secs"]))[:5]
    return {"total": len(rows), "src": src, "miss": miss, "slow": slow}


def run_full(apps_scope=None):
    """全量（或指定范围）取数，返回每条结果。"""
    names = list(apps_scope or [])
    if not names:
        return []
    # 用装好的 pageq（它记得自己该用哪个解释器，必须带 playwright 的那个），
    # 别用 sys.executable——系统 python3 里没有 playwright。
    shim = os.path.expanduser("~/.local/bin/pageq")
    if os.path.exists(shim):
        base = [shim]
    else:
        pyf = os.path.join(HERE, ".python")
        interp = open(pyf).read().strip() if os.path.exists(pyf) else sys.executable
        base = [interp, os.path.join(HERE, "pageq.py")]
    cmd = base + ["--app"] + names + ["--json", "--no-shot"]
    t0 = time.time()
    pr = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    secs = round(time.time() - t0, 1)
    try:
        data = json.loads(pr.stdout.strip().splitlines()[-1])
    except Exception:
        return [{"app": "_all", "status": "error", "secs": secs, "chars": 0,
                 "msg": (pr.stderr or pr.stdout)[-300:]}]
    for r in data.get("results", []):
        r["_wall"] = secs
    return data.get("results", [])


def summarize_results(results):
    st = {}
    for r in results:
        st[r["status"]] = st.get(r["status"], 0) + 1
    total_secs = sum(float(r.get("secs") or 0) for r in results)
    return {
        "n": len(results),
        "status": st,
        "secs": round(total_secs, 1),
        "per_page": round(total_secs / len(results), 2) if results else 0,
        "slow": [{"app": r["app"], "secs": r["secs"]} for r in
                 sorted(results, key=lambda x: -float(x.get("secs") or 0))[:5]],
        "thin": [r["app"] for r in results if r["status"] == "thin"][:10],
        "bad": [{"app": r["app"], "status": r["status"]} for r in results
                if r["status"] in ("error", "bad", "redirect")][:10],
        "dead": [r["app"] for r in results if "404" in (r.get("flags") or [])],
    }


def prev_snapshot():
    if not os.path.exists(HISTORY):
        return None
    last = None
    for line in open(HISTORY, encoding="utf-8"):
        try:
            last = json.loads(line)
        except Exception:
            pass
    return last


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--quick", action="store_true", help="不开浏览器：流程体检 + 路由评分 + 日志体检")
    g.add_argument("--full", action="store_true", help="全量取数回归（127 应用）")
    ap.add_argument("--apps", default="", help="--full 时只跑这些应用（逗号分隔），默认全部")
    ap.add_argument("--model", default="", help="路由评分用的本地模型")
    ap.add_argument("--no-llm", action="store_true", help="路由评分只测关键词")
    ap.add_argument("--prune", action="store_true",
                    help="兼容旧参数：--full 现已默认自动剔除 404 路由（存到 routes_dead.json，可回退）")
    ap.add_argument("--no-prune", action="store_true",
                    help="配合 --full：本次不自动剔出 404 路由")
    a = ap.parse_args()

    os.makedirs(REPORTS, exist_ok=True)
    t0 = time.time()
    flows = load_json("flows.json", {})
    routes = load_json("routes.json", {}).get("apps", {})
    ver = (load_json("VERSION", "") if False else
           (open(os.path.join(HERE, "VERSION")).read().strip()
            if os.path.exists(os.path.join(HERE, "VERSION")) else "?"))

    flow_bad = check_flows(flows, routes)
    route_rows = score_routing(flows, use_llm=not a.no_llm, model=a.model)
    hit = sum(1 for r in route_rows if r["ok"])
    acc = round(100.0 * hit / len(route_rows), 1)
    kw_hit = sum(1 for r in route_rows if r["ok"] and r["how"] == "kw")
    llm_hit = sum(1 for r in route_rows if r["ok"] and r["how"] == "llm")
    wrong = [r for r in route_rows if not r["ok"] and r["got"]]
    log = check_log()
    howto = check_howto(model=a.model)
    h_hit = sum(1 for r in howto["rows"] if r["ok"])

    full = None
    if a.full:
        scope = [s.strip() for s in a.apps.split(",") if s.strip()] or list(routes)
        results = run_full(scope)
        full = summarize_results(results)

    pruned = []
    if full and full.get("dead") and not a.no_prune:
        rp_path = os.path.join(HERE, "routes.json")
        dead_path = os.path.join(HERE, "routes_dead.json")
        raw = load_json("routes.json", {})
        apps = raw.get("apps", {})
        dead_log = load_json("routes_dead.json", {})
        for name in full["dead"]:
            if name in apps:
                dead_log[name] = {"url": apps.pop(name),
                                  "pruned_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
                pruned.append(name)
        json.dump({"generated_at": raw.get("generated_at", ""), "apps": apps},
                  open(rp_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        json.dump(dead_log, open(dead_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        routes = apps
        print(f"== 剔除 {len(pruned)} 条失效路由：{'、'.join(pruned)}（备份在 routes_dead.json）")

    prev = prev_snapshot()
    now = dt.datetime.now()
    snap = {"ts": now.strftime("%Y-%m-%d %H:%M:%S"), "version": ver,
            "mode": "full" if a.full else "quick",
            "route_acc": acc, "route_kw": kw_hit, "route_llm": llm_hit,
            "cases": len(route_rows), "flow_bad": len(flow_bad),
            "howto_n": howto["total"], "howto_acc": round(100.0 * h_hit / max(1, len(howto["rows"])), 1)}
    if full:
        snap.update({"pages": full["n"], "per_page": full["per_page"],
                     "page_secs": full["secs"], "status": full["status"],
                     "scope": ("all" if full["n"] >= len(routes) else
                               ",".join([r["app"] for r in results if r.get("app")])[:200])})

    # --- 建议 ---
    tips = []
    if flow_bad:
        tips.append(f"修流程表：{flow_bad[0]}")
    for r in wrong:
        tips.append(f"问法「{r['q']}」被判成「{r['got']}」，期望「{r['want'] or '未命中'}」——补关键词或调提示词")
    for r in howto["rows"]:
        if not r["ok"]:
            tips.append(f"操作指引问法「{r['q']}」命中「{r['got'] or '无'}」，期望「{r['want'] or '不该命中'}」——查 howto.json 关键词")
    if not howto["total"]:
        tips.append("howto.json 缺失：跑 pageq --howto-sync 从平台「教育百问」同步操作指引")
    import pageq as _Q
    neg = {q for q, w in CASES if not w}
    for q, n in sorted(log.get("miss", {}).items(), key=lambda x: -x[1])[:3]:
        if _Q.pick_flow(flows, q)[0]:
            continue        # 当时没命中，但现在关键词已经补上了，别再报
        if q in neg or _Q.looks_like_howto(q):
            continue        # 负样本/操作类问法本来就不该进流程表
        tips.append(f"日志里「{q}」问了 {n} 次都没命中，值得加进 flows.json")
    if full:
        for s in full["slow"][:3]:
            if float(s["secs"] or 0) > 6:
                tips.append(f"「{s['app']}」单页 {s['secs']}s，明显慢于均值，查是不是在等图表/懒加载")
        if full.get("dead"):
            tips.append(f"「{'、'.join(full['dead'])}」返回 404（路由已失效），"
                        f"用 --prune 剔出 routes.json，别再每次白跑")
        if full["status"].get("error") or full["status"].get("bad"):
            tips.append(f"有 {len(full['bad'])} 个页面报错，看是限流还是路由失效")
        same_scope = prev and prev.get("scope") == snap.get("scope") and prev.get("per_page")
        if same_scope and full["per_page"] > prev["per_page"] * 1.3:
            tips.append(f"单页耗时从 {prev['per_page']}s 涨到 {full['per_page']}s（+30% 以上），"
                        f"可能是平台变慢或判据失效")
    if not tips:
        tips.append("没发现要修的地方")

    # --- 写报告 ---
    lines = [f"# pageq 自检 {now.strftime('%Y-%m-%d %H:%M')}",
             "",
             f"- 版本：{ver}",
             f"- 模式：{'全量回归' if a.full else '快速检查'}",
             f"- 用时：{round(time.time() - t0, 1)}s",
             "",
             "## 一、路由准确率",
             "",
             f"共 {len(route_rows)} 条固定问法，命中 {hit} 条 = **{acc}%**"
             f"（关键词 {kw_hit} / 本地模型 {llm_hit} / 未命中 {len(route_rows) - hit}）",
             "",
             "| 问法 | 期望 | 实际 | 走哪条 |",
             "|---|---|---|---|"]
    for r in route_rows:
        flag = "" if r["ok"] else " ❌"
        lines.append(f"| {r['q']} | {r['want'] or '未命中'} | {r['got'] or '未命中'}{flag} | {r['how']} |")
    lines += ["", "## 二、操作指引", "",
              f"指引 {howto['total']} 条（带正文 {howto['docs']} 条），固定问法命中 {h_hit}/{len(howto['rows'])}",
              "", "| 问法 | 期望 | 命中 |", "|---|---|---|"]
    for r in howto["rows"]:
        lines.append(f"| {r['q']} | {r['want'] or '不该命中'} | {r['got'] or '未命中'}{'' if r['ok'] else ' ❌'} |")
    lines += ["", "## 三、流程表体检", ""]
    lines.append(f"流程 {len([k for k in flows if not k.startswith('_')])} 条，问题 {len(flow_bad)} 个")
    for b in flow_bad:
        lines.append(f"- {b}")
    if full:
        lines += ["", "## 四、取数回归", "",
                  f"- 页面 {full['n']} 个，总耗时 {full['secs']}s，单页均值 {full['per_page']}s",
                  f"- 状态分布：{json.dumps(full['status'], ensure_ascii=False)}",
                  f"- 最慢：{'、'.join('{} {}s'.format(s['app'], s['secs']) for s in full['slow'])}",
                  f"- 正文过少：{'、'.join(full['thin']) or '无'}",
                  f"- 失败：{'、'.join(b['app'] + '(' + b['status'] + ')' for b in full['bad']) or '无'}"]
        if prev and prev.get("per_page") and prev.get("scope") == snap.get("scope"):
            lines.append(f"- 与上次比（同范围）：单页 {prev['per_page']}s → {full['per_page']}s，"
                         f"路由 {prev.get('route_acc')}% → {acc}%")
    if pruned:
        lines += ["", f"- 本次剔除失效路由 {len(pruned)} 条：{'、'.join(pruned)}"]
    lines += ["", "## 五、日志体检", "",
              f"最近 {log.get('total', 0)} 次查询，命中来源：{json.dumps(log.get('src', {}), ensure_ascii=False)}"]
    if log.get("miss"):
        lines.append(f"没命中的问法：{'、'.join(list(log['miss'])[:5])}")
    lines += ["", "## 六、建议", ""]
    lines += [f"{i}. {t}" for i, t in enumerate(tips, 1)]

    md = "\n".join(lines) + "\n"
    rp = os.path.join(REPORTS, f"selftest-{now.strftime('%Y%m%d-%H%M')}.md")
    open(rp, "w", encoding="utf-8").write(md)
    with open(HISTORY, "a", encoding="utf-8") as f:
        f.write(json.dumps(snap, ensure_ascii=False) + "\n")

    print(md)
    print(f"== 报告：{rp}")

    if full and (full["status"].get("error") or full["status"].get("bad")):
        return 1
    if full and full["status"].get("thin", 0) > full["n"] * 0.1:
        return 2
    if acc < 85 or (howto["rows"] and 100.0 * h_hit / len(howto["rows"]) < 85):
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())