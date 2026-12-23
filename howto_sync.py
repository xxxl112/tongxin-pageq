#!/usr/bin/env python3
"""同步「操作指引」知识库：从系统「教育百问」抓全部问答，存成本地 howto.json。

教育百问是平台自带的操作问答库（问题 + 关键词 + 所属应用 + 回答/链接）。
pageq --howto / --ask 里的“操作指引”分支读的就是这份本地快照，取数不登录也能给指引。

用法：
  PY=$(cat ~/.local/share/tongxin-pageq/.python)
  "$PY" howto_sync.py            # 同步到本目录 howto.json
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pageq as Q  # noqa: E402

from playwright.sync_api import sync_playwright  # noqa: E402

# 指引正文是从平台截图 OCR 出来的，会把界面上的身份证号、手机号一起带下来。
# 这份快照会随工具发给别人用，落盘前先打码（保留位数，看得出是什么字段，但拿不到真实号码）。
_PII_ID = re.compile(r"(?<!\d)(\d{6})\d{8}(\d{3}[\dXx])(?!\d)")
_PII_PHONE = re.compile(r"(?<!\d)(1[3-9])\d{8}(\d)(?!\d)")


def mask_pii(text):
    if not text:
        return text
    text = _PII_ID.sub(lambda m: f"{m.group(1)}********{m.group(2)}", text)
    text = _PII_PHONE.sub(lambda m: f"{m.group(1)}********{m.group(2)}", text)
    return text


def main():
    acct_file = (os.environ.get("TXQ_ACCT")
                 or next((c for c in Q.ACCT_CANDIDATES if os.path.exists(c)), ""))
    acct = json.load(open(acct_file)) if acct_file and os.path.exists(acct_file) else None

    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        sp = Q.session_path()
        ctx = b.new_context(viewport={"width": 1400, "height": 900},
                            storage_state=sp if os.path.exists(sp) else None)
        pg = ctx.new_page()
        if not Q.try_reuse(pg, sp):
            if not acct:
                sys.exit("登录态失效且没有账号文件")
            Q.login(pg, acct, "")
            ctx.storage_state(path=sp)
        rows = pg.evaluate("""async()=>{
          const t=localStorage.getItem('token')||'';
          const h={Authorization:t, token:t,
                   orgid:localStorage.getItem('orgId')||'',
                   campusid:localStorage.getItem('campusId')||''};
          let all=[], page=1;
          while(page<=50){
            const r=await fetch('/api/question/que/pageListPc?page='+page+'&rows=100',{headers:h});
            const j=await r.json(); const d=j.data||{};
            all=all.concat(d.records||[]);
            if(page>=(d.pages||1)) break; page++;
          }
          return all;
        }""")
        # 语雀链接类指引：渲染正文，落到 doc_text（操作路径/步骤直接可读，不必再点开链接）
        import re as _re
        n_doc = 0
        for r in rows:
            ans = (r.get("answer") or "").strip()
            if not ans.startswith("http"):
                continue
            try:
                dp = ctx.new_page()
                dp.goto(ans, wait_until="networkidle", timeout=45000)
                dp.wait_for_timeout(800)
                txt = dp.inner_text("body")
                dp.close()
                lines = []
                for ln in txt.splitlines():
                    ln = ln.strip()
                    if not ln or ln in ("MD", "免费使用"):
                        continue
                    if lines and lines[-1] == ln:
                        continue
                    lines.append(ln)
                doc = "\n".join(lines)[:3200]
                r["doc_text"] = doc
                n_doc += 1
                print(f"  [doc {n_doc}] {r.get('name','')[:24]} → {len(doc)}字")
            except Exception as e:
                print(f"  [doc 失败] {r.get('name','')[:24]}: {e}")
        b.close()

    out = []
    for r in rows:
        e = {
            "name": r.get("name") or "",
            "keywords": r.get("keyword") or [],
            "typeName": r.get("typeName") or "",
            "answer": r.get("answer") or "",
            "replyTypesName": r.get("replyTypesName") or "",
        }
        if r.get("doc_text"):
            e["doc_text"] = mask_pii(r["doc_text"])
        out.append(e)
    path = os.path.join(HERE, "howto.json")
    json.dump(out, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"== 已同步操作指引 {len(out)} 条 → {path}")


if __name__ == "__main__":
    main()