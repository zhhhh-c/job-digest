#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
job-digest · 更新网页版（docs/index.html）里自带的数据

网页版就一个 HTML 文件，给不想装东西的人用。这里把两样东西写进它的 <script id="D"> 那一行：
    1. 方向关键词（presets/商科.json）和默认排除词（config.example.json）
    2. 香港岗位：examples/pool_hk_2027.csv + 本机最近一次关注公司查岗的结果（有的话），去掉过期的
大陆岗位不写进去：网页打开时由访问者的浏览器自己去 campus-recruitment 读。

    python tools/build_web.py          更新
    python tools/build_web.py --check  只看有没有过时（方向关键词改了、忘了重跑）
"""
import os
import re
import sys
import json
import argparse
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import jdlib  # noqa: E402
import pool  # noqa: E402
import jd_flags  # noqa: E402

PAGE = os.path.join(jdlib.ROOT, "docs", "index.html")
LINE = re.compile(r'(<script type="application/json" id="D">)(.*?)(</script>)', re.S)
HK_FILES = ("examples/pool_hk_2027.csv", "data/hk_watch.csv", "data/cn_watch_hk.csv")   # 只用公开来源，不碰手动补录和学校邮件


def rules():
    with open(jdlib.resolve("config.example.json"), encoding="utf-8") as f:
        ex = json.load(f)
    presets = {}
    for d in pool.all_presets():
        presets[d["name"]] = {k: v for k, v in d.items() if k in ("title", "industry", "company", "exclude_title")}
        extra = set(d) - set(presets[d["name"]]) - {"name"}
        if any(not k.startswith("_") for k in extra):
            raise RuntimeError("方向「%s」用了网页版还不认识的规则：%s" % (d["name"], "、".join(sorted(extra))))
    return {"presets": presets, "fin": pool.FIN_HINT, "ex_cn": ex["exclude_title"], "ex_hk": ex["exclude_title_hk"]}


def hk_rows(today=None):
    today = today or datetime.date.today()
    out, seen, newest = [], {}, ""
    for f in HK_FILES:
        p = jdlib.resolve(f)
        if not os.path.exists(p):
            continue
        for r in pool.load_pool(p):
            d = pool.parse_date(r.get("deadline"))
            url = (r.get("apply_url") or "").strip()
            key = (r["company"].strip(), pool.norm_title(r["title"]))
            if (d and d < today) or not url.startswith("http"):
                continue
            hand = r["id"].startswith("hkc-")
            at = "2026-10-11" if hand else r["_snap"].isoformat()          # 人工名单是那天逐条打开官网核实的
            newest = max(newest, at)
            dup = seen.get(key) or seen.get(pool.norm_url(url))
            if dup:                                      # 人工名单里的岗位，后来自动查岗又查到了 = 还挂着
                dup["at"] = max(dup["at"], at)
                continue
            note = "；".join(x for x in re.split("；", r.get("reasons") or "") if x and not x.startswith("直链=")) if hand else ""
            out.append({"id": r["id"], "co": r["company"].strip(), "ti": r["title"].strip(), "ci": "香港",
                        "dl": d.isoformat() if d else "", "dt": (r.get("deadline_text") or "").strip(), "u": url,
                        "ty": "实习" if "实习" in (r.get("type") or "") else "校招", "ind": (r.get("industry") or "").strip(),
                        "tags": sorted(pool.row_tags(r)), "at": at, "sc": int(pool._num(r.get("score"))),
                        "note": note.strip(), "f": jd_flags.flags(r["id"])})
            seen[key] = seen[pool.norm_url(url)] = out[-1]
    return out, newest


def dump(d):
    return json.dumps(d, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def read():
    with open(PAGE, encoding="utf-8", newline="") as f:
        s = f.read()
    return s, json.loads(LINE.search(s).group(2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只检查，不写")
    args = ap.parse_args()
    s, old = read()
    new = rules()
    if args.check:
        ok = all(old.get(k) == v for k, v in new.items())
        print("网页版的方向关键词是最新的" if ok else "方向关键词改过了：跑一次 python tools/build_web.py")
        return 0 if ok else 1
    new["hk"], new["hk_date"] = hk_rows()
    s = LINE.sub(lambda m: m.group(1) + dump(new) + m.group(3), s, count=1)
    with open(PAGE + ".tmp", "w", encoding="utf-8", newline="") as f:
        f.write(s)
    jdlib.replace_file(PAGE + ".tmp", PAGE)
    print("网页版已更新：香港岗位 %d 个（更新到 %s），%d KB" % (len(new["hk"]), new["hk_date"], len(s.encode("utf-8")) // 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
