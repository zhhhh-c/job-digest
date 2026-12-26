#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
job-digest · 更新网页版（docs/index.html）里自带的数据

网页版就一个 HTML 文件，给不想装东西的人用。这里把两样东西写进它的 <script id="D"> 那一行：
    1. 方向关键词（presets/商科.json）和默认排除词（config.example.json）
    2. 香港岗位：examples/pool_hk_2027.csv + 关注公司查岗的结果，去掉过期的
大陆岗位不写进去：网页打开时由访问者的浏览器自己去 campus-recruitment 读。

香港岗位每天由 GitHub 自动更新（.github/workflows/web-hk.yml 跑 --fetch 再提交），平时不用管；
改了 presets/商科.json 或示例配置的排除词，才要自己跑一次不带参数的。

    python tools/build_web.py          更新方向关键词；本机查岗的结果比网页里的新，就连香港岗位一起更新
    python tools/build_web.py --fetch  先去各家官网查一遍，再更新（自动任务用的）
    python tools/build_web.py --check  只看有没有过时（方向关键词改了、忘了重跑）
"""
import os
import re
import sys
import json
import time
import argparse
import datetime
import concurrent.futures as cf

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import jdlib  # noqa: E402
import pool  # noqa: E402
import jd_flags  # noqa: E402
import watch_hk  # noqa: E402
import watch_cn  # noqa: E402

PAGE = os.path.join(jdlib.ROOT, "docs", "index.html")
LINE = re.compile(r'(<script type="application/json" id="D">)(.*?)(</script>)', re.S)
HAND = "examples/pool_hk_2027.csv"
WATCHED = {"data/hk_watch.csv": "watchlist_hk.json", "data/cn_watch_hk.csv": "watchlist_cn.json"}   # 只用公开来源，不碰手动补录和学校邮件
KEEP_DAYS = 60       # 官网查不到的公司，沿用网页里上次的岗位，最多这么多天
JD_RETRY = 3         # JD 没读到的，隔几天再试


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


def _names(watchlist):
    return {c["name"] for c in jdlib.load_json(jdlib.resolve(watchlist), {}).get("companies") or []}


def local_date():
    """本机最近一次查岗是哪天；没查过返回空。"""
    return max((pool._file_date(jdlib.resolve(f)).isoformat() for f in WATCHED if os.path.exists(jdlib.resolve(f))), default="")


def hk_rows(today=None, old=(), unseen=None):
    """→ (岗位列表, 最新的查岗日期)。
    old = 网页里现在的岗位；unseen = 这次没查成的公司：它们的岗位从 old 里沿用，日期还是上次查到的那天。
    不传 unseen 时，看本机哪份查岗结果不存在，就当那份名单上的公司都没查。"""
    today = today or datetime.date.today()
    if unseen is None:
        unseen = set().union(*[_names(w) for f, w in WATCHED.items() if not os.path.exists(jdlib.resolve(f))])
    out, seen, was = [], {}, {r["id"]: r for r in old}
    down = jdlib.load_json(jdlib.resolve(watch_hk.STATUS), {})          # 哪家从哪天起查不到

    def add(r):
        key, u = (r["co"], pool.norm_title(r["ti"])), pool.norm_url(r["u"])
        dup = seen.get(key) or seen.get(u)
        if dup:                                          # 人工名单里的岗位，后来自动查岗又查到了 = 还挂着
            dup["at"] = max(dup["at"], r["at"])
            return
        out.append(r)
        seen[key] = seen[u] = r

    for f in (HAND,) + tuple(WATCHED):
        p = jdlib.resolve(f)
        if not os.path.exists(p):
            continue
        for r in pool.load_pool(p):
            d = pool.parse_date(r.get("deadline"))
            url = (r.get("apply_url") or "").strip()
            if (d and d < today) or not url.startswith("http"):
                continue
            hand = r["id"].startswith("hkc-")
            note = "；".join(x for x in re.split("；", r.get("reasons") or "") if x and not x.startswith("直链=")) if hand else ""
            x = {"id": r["id"], "co": r["company"].strip(), "ti": r["title"].strip(), "ci": "香港",
                 "dl": d.isoformat() if d else "", "dt": (r.get("deadline_text") or "").strip(), "u": url,
                 "ty": "实习" if "实习" in (r.get("type") or "") else "校招", "ind": (r.get("industry") or "").strip(),
                 "tags": sorted(pool.row_tags(r)),
                 "sc": int(pool._num(r.get("score"))), "note": note.strip()}
            prev, snap = was.get(x["id"]), r["_snap"].isoformat()
            # 最后一次确认它还挂着是哪天：人工名单是 2026-10-11 逐条打开官网核实的；查不到的公司，只算到开始查不到那天
            at = "2026-10-11" if hand else min(snap, (down.get(r.get("watch")) or {}).get("since") or snap)
            x["at"] = max(at, prev["at"]) if prev else at
            add(dict(x, **_jd(x["id"], prev)))
    got = {r["id"] for r in out}
    for r in old:
        if (r["id"].startswith("w-") and r["id"] not in got and r["co"] in unseen and not (r["dl"] and r["dl"] < today.isoformat())
                and (today - datetime.date.fromisoformat(r["at"])).days <= KEEP_DAYS):
            add(dict(r, **_jd(r["id"], r)))
    return out, max((r["at"] for r in out), default="")


# ───────────────────────── JD 里的粤语 / 永居要求 ─────────────────────────

def _jd(rid, prev):
    """→ {"f": 标签, "j": 1 = 读到过 JD；日期 = 那天试过、没读到；"" = 还没读}。本机读过的用本机的，不然沿用网页里记的。"""
    e = jd_flags.load().get(rid)
    if e and (e.get("ok") or not (prev or {}).get("j") == 1):
        return {"f": e.get("f") or [], "j": 1 if e.get("ok") else e.get("d", "")}
    return {"f": (prev or {}).get("f") or [], "j": (prev or {}).get("j") or (1 if (prev or {}).get("f") else "")}


def read_jds(rows, unseen=(), today=None, budget=150):
    """没读过 JD 的读一遍（读到过的不再读；这次把我们拦下来的公司也不去读）。→ (读到几个, 要读几个)"""
    today = today or datetime.date.today()

    def due(r):
        if r["j"] == 1 or r["co"] in unseen:
            return False
        return not r["j"] or (today - datetime.date.fromisoformat(r["j"])).days >= JD_RETRY

    todo, t0, n = [r for r in rows if due(r)], time.time(), 0

    def one(r):
        return jd_flags.jd_text(r["u"]) if time.time() - t0 < budget else None      # 超时了：剩下的明天再读

    with cf.ThreadPoolExecutor(4) as ex:
        for r, text in zip(todo, ex.map(one, todo)):
            if text:
                r["f"], r["j"] = jd_flags.flags_of(text), 1
                n += 1
            elif text is not None:
                r["j"] = today.isoformat()
    return n, len(todo)


# ───────────────────────── 去官网查 ─────────────────────────

def fetch():
    """两份关注名单都查一遍。→ 没查成的公司（被拦、网站挂了、没装 Playwright）；一家都没查成就报错，不动网页。"""
    cfg, unseen, everyone = pool.load_config(), set(), set()
    for mod, wl in ((watch_hk, "watchlist_hk.json"), (watch_cn, "watchlist_cn.json")):
        msg, fails = mod.run(cfg)
        print(msg)
        for f in fails:
            print("  ✗", f)
        unseen |= set(mod.LAST_FAILED)
        everyone |= _names(wl)
    if unseen >= everyone:
        raise SystemExit("一家都没查成，网页没动")
    return unseen


def dump(d):
    return json.dumps(d, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def read():
    with open(PAGE, encoding="utf-8", newline="") as f:
        s = f.read()
    return s, json.loads(LINE.search(s).group(2))


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只检查，不写")
    ap.add_argument("--fetch", action="store_true", help="先去各家官网查一遍")
    args = ap.parse_args()
    s, old = read()
    new = rules()
    if args.check:
        ok = all(old.get(k) == v for k, v in new.items())
        print("网页版的方向关键词是最新的" if ok else "方向关键词改过了：跑一次 python tools/build_web.py")
        return 0 if ok else 1
    unseen = fetch() if args.fetch else None
    if args.fetch or local_date() >= old["hk_date"]:
        new["hk"], new["hk_date"] = hk_rows(old=old["hk"], unseen=unseen)
    else:
        new["hk"], new["hk_date"] = old["hk"], old["hk_date"]
        print("网页里的香港岗位比本机查的新，没动")
    if args.fetch:
        print("读到 %d 个岗位的 JD（要读 %d 个）" % read_jds(new["hk"], unseen))
    had, has = {r["id"] for r in old["hk"]}, {r["id"] for r in new["hk"]}
    s = LINE.sub(lambda m: m.group(1) + dump(new) + m.group(3), s, count=1)
    with open(PAGE + ".tmp", "w", encoding="utf-8", newline="") as f:
        f.write(s)
    jdlib.replace_file(PAGE + ".tmp", PAGE)
    print("网页版已更新：香港岗位 %d 个（新 %d，撤下 %d，更新到 %s），%d KB" % (
        len(has), len(has - had), len(had - has), new["hk_date"], len(s.encode("utf-8")) // 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
