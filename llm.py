"""本地模型（Ollama）接线。

两个用途：
  1. --ask 关键词没命中时，让本机模型从 flows.json 里挑一条（意图识别兜底）；
  2. --answer 取到页面后，让本机模型只依据页面正文把问题答成一句话。

只连本机 127.0.0.1:11434，不联网、不外传数据。模型没装/没起时静默降级，不影响取数。
环境变量：PAGEQ_LLM 指定默认模型，PAGEQ_OLLAMA 换地址。
"""

import json
import os
import urllib.request

BASE = (os.environ.get("PAGEQ_OLLAMA") or "http://127.0.0.1:11434").rstrip("/")
DEFAULT_MODEL = os.environ.get("PAGEQ_LLM") or "qwen4:35b-a3b-nvfp4"
FALLBACK = ("qwen4:35b-a3b-nvfp4", "qwen3.8-27b-32k:latest", "qwen3.5-122b-32k:latest")


def list_models(timeout=3):
    try:
        with urllib.request.urlopen(f"{BASE}/api/tags", timeout=timeout) as r:
            return [m.get("name", "") for m in json.loads(r.read()).get("models", [])]
    except Exception:
        return []


def pick_model(prefer=""):
    """按 偏好 → 默认 → 兜底 的顺序挑一个本机真有的模型；一个都没有返回 ""。"""
    have = list_models()
    if not have:
        return ""
    for name in (prefer, DEFAULT_MODEL) + FALLBACK:
        if not name:
            continue
        if name in have:
            return name
        tag = name.split(":")[0]
        for h in have:
            if h.split(":")[0] == tag:
                return h
    return have[0]


def gen(prompt, model="", num_predict=64, num_ctx=4096, timeout=180):
    """跑一次补全；think=False 是关键——思考型模型会把 num_predict 全花在思考上，回空串。"""
    m = model or pick_model()
    if not m:
        return ""
    body = {
        "model": m, "prompt": prompt, "stream": False, "think": False,
        "options": {"temperature": 0, "num_predict": num_predict, "num_ctx": num_ctx},
    }
    req = urllib.request.Request(f"{BASE}/api/generate", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.loads(r.read())
    return (j.get("response") or "").strip()


def pick_flow(question, flows, model=""):
    """让本地模型从流程清单里挑一条；挑不出返回 ""。"""
    lines = []
    for k, v in flows.items():
        if k.startswith("_"):
            continue
        kws = "、".join(v.get("keywords", [])[:6])
        lines.append(f"- {k}：{v.get('desc') or kws}")
    if not lines or not question:
        return ""
    prompt = ("你是校园管理系统取数助手。根据用户的话，从清单里选最贴合的一项。\n"
              "只输出清单里的名字，不要解释；一项都不贴合就只输出 无。\n\n清单：\n"
              + "\n".join(lines) + f"\n\n用户：{question}\n答案：")
    try:
        out = gen(prompt, model, num_predict=24, timeout=60)
    except Exception:
        return ""
    out = (out.splitlines() or [""])[0].strip().strip("：:。.,，\"'“”")
    for k in flows:
        if k.startswith("_"):
            continue
        if out == k or (out and out.startswith(k)):
            return k
    return ""


def answer(question, text, model="", limit=6000):
    """只依据页面正文回答问题，别让它编。"""
    text = (text or "").strip()
    if not text or not question:
        return ""
    prompt = ("下面是从校园系统页面读到的内容。只依据这些内容回答用户的问题，"
              "说清关键数字和涉及的人/班级；内容里没有就直说“页面上没有”。60 字以内。\n\n"
              f"【页面内容】\n{text[:limit]}\n\n【用户问题】{question}\n【回答】")
    try:
        return gen(prompt, model, num_predict=200, num_ctx=8192, timeout=180)
    except Exception:
        return ""

def pick_howto(question, howto, model=""):
    """从操作指引清单里挑一条最贴合的（返回 name，挑不出返回 ""）。"""
    lines = []
    for e in howto or []:
        nm = e.get("name", "")
        tp = e.get("typeName", "")
        if nm:
            lines.append(f"- {nm}（{tp}）")
    if not lines or not question:
        return ""
    prompt = ("你是校园管理系统操作助手。根据用户的话，从下面的操作问答标题里选最贴合的一条。\n"
              "只输出标题原文，不要解释；一条都不贴合就只输出 无。\n\n清单：\n"
              + "\n".join(lines) + f"\n\n用户：{question}\n答案：")
    try:
        out = gen(prompt, model, num_predict=48, timeout=60)
    except Exception:
        return ""
    out = (out.splitlines() or [""])[0].strip().strip("：:。.,，\"'“”")
    for e in howto or []:
        if out and (out == e.get("name") or out.startswith(e.get("name", "\0"))):
            return e.get("name")
    return ""
