#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
job-digest · 校招总表导入（每两三天更新一次的公开表）

从开源项目 HU-eun/campus-recruitment 公开的 data/jobs.json 下载（1.2 万条 2027 届校招 / 实习，约 2MB），
转成岗位池 CSV。对方仓库没写许可证，所以这里**只在你自己的电脑上下载来用**，数据不放进本仓库、也不再分发。

    2027 届的、没过期的才要；没写截止日又超过 max_age_days 天没更新的不要
    工作地写了香港、且总共不超过 3 个城市的 → 香港池（data/campus_hk.csv）；其余 → 大陆池（data/campus_cn.csv）
    「投递方式」没给网址的（文中扫码投递这类）→ 链接用公告地址，原话记在备注里

    python tools/import_campus.py            下载并转换
    python tools/import_campus.py --file x   用本地的 jobs.json
"""
import os
import re
import sys
import gzip
import json
import hashlib
import argparse
import datetime
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import jdlib  # noqa: E402
import pool  # noqa: E402
import import_cn  # noqa: E402

# 第二个是同一份文件的公共加速地址，第一个连不上时用
DEFAULT_URLS = ["https://raw.githubusercontent.com/HU-eun/campus-recruitment/main/data/jobs.json",
                "https://cdn.jsdelivr.net/gh/HU-eun/campus-recruitment@main/data/jobs.json"]
DEFAULT_OUT = "data/campus_cn.csv"
DEFAULT_OUT_HK = "data/campus_hk.csv"
URL_RE = re.compile(r"https?://[^\s\"'<>，。；、）)\]}]+")
HK_MAX_CITIES = 3                       # 「北京 / 上海 / …… / 香港」一长串的多半是大陆岗，不算香港岗


def opts(cfg):
    o = dict((cfg.get("sources") or {}).get("campus_import") or {})
    o.setdefault("urls", DEFAULT_URLS)
    o.setdefault("out", DEFAULT_OUT)
    o.setdefault("out_hk", DEFAULT_OUT_HK)
    o.setdefault("graduates", ["2027届"])
    o.setdefault("max_age_days", 120)
    return o


def _list(v):
    """这份表的多选列有时是列表、有时是空字符串。"""
    return [str(x).strip(" \u200b") for x in (v if isinstance(v, list) else [v]) if str(x or "").strip(" \u200b")]


def _day(t):
    d, _ = import_cn.parse_deadline(str(t or ""))
    return d


def fetch(urls):
    err = None
    for u in urls:
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "job-digest", "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=90) as r:
                b = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    b = gzip.decompress(b)
            return json.loads(b.decode("utf-8"))
        except Exception as e:
            err = e
    raise err


def convert(jobs, cfg, today=None):
    """→ {"cn": [...], "hk": [...]}"""
    today = today or datetime.date.today()
    o = opts(cfg)
    grads = set(o["graduates"] or [])
    presets = pool.all_presets(cfg)
    out, seen = {"cn": [], "hk": []}, set()
    # 新的在前：同一个岗位登记了两次，留新的那条
    for j in sorted(jobs, key=lambda x: _day(x.get("更新时间")), reverse=True):
        company = " ".join(str(j.get("公司名称") or "").split())
        title = " ".join(str(j.get("招聘岗位") or "").split())
        tg, batch, cities = _list(j.get("招聘对象")), _list(j.get("批次")), _list(j.get("工作地点"))
        if not company or not title or not tg or (grads and not grads & set(tg)):
            continue
        updated = _day(j.get("更新时间"))
        deadline, kind = import_cn.parse_deadline(j.get("截止时间"))
        if deadline and deadline < today.isoformat():
            continue
        age = (today - datetime.date.fromisoformat(updated)).days if updated else 999
        if not deadline and age > int(o["max_age_days"]):
            continue
        rid = "cr-" + hashlib.sha1("|".join((company, title[:80], "/".join(batch))).encode("utf-8")).hexdigest()[:10]
        if rid in seen:
            continue
        seen.add(rid)
        how = str(j.get("投递方式") or "").strip()
        m, notice = URL_RE.search(how), URL_RE.search(str(j.get("官方公告") or ""))
        exam = _list(j.get("是否需要笔试"))
        r = {
            "id": rid, "company": company, "title": title, "city": " / ".join(cities),
            "deadline": deadline, "deadline_kind": kind, "deadline_text": str(j.get("截止时间") or "").strip(),
            "apply_url": m.group(0) if m else notice.group(0) if notice else "",
            "type": "实习" if batch and all("实习" in b for b in batch) else "校招",
            "industry": "/".join(_list(j.get("行业大类"))),
            "score": 50 + max(0, 30 - age),              # 跟 import_cn 一样：越新登记的越靠前（50–80）
            "first_seen": updated,                       # 这条信息的日期，pool 按它判断旧不旧
            "reasons": "；".join(x for x in (
                "批次：" + "/".join(batch) if batch else "",
                "届别：" + "/".join(tg),
                "笔试：" + "/".join(exam) if exam else "",
                "投递：" + how[:60] if how and not m else "",
                "公告：" + notice.group(0) if notice and m and notice.group(0) != m.group(0) else "") if x),
        }
        r["tags"] = pool.auto_tags(r, presets)
        out["hk" if "香港" in cities and len(cities) <= HK_MAX_CITIES else "cn"].append(r)
    return out


def run(cfg, local_file=None):
    o = opts(cfg)
    jobs = json.load(open(local_file, encoding="utf-8")) if local_file else fetch(o["urls"])
    if not isinstance(jobs, list) or not any(isinstance(j, dict) and j.get("公司名称") and j.get("招聘岗位") for j in jobs):
        raise RuntimeError("校招总表的格式变了，这次没导入，先用上次的")
    rows = convert([j for j in jobs if isinstance(j, dict)], cfg)
    newest = max((_day(j.get("更新时间")) for j in jobs if isinstance(j, dict)), default="")
    for k, p in (("hk", o["out_hk"]), ("cn", o["out"])):   # out 最后写：它的修改时间用来判断该不该刷新
        p = jdlib.resolve(p)
        pool.write_pool(p, rows[k])
        if newest:
            with open(p + ".date", "w", encoding="utf-8") as f:
                f.write(min(newest, datetime.date.today().isoformat()))
    return "校招总表 %d 条 → 还能投的 %d 条（大陆 %d · 香港 %d，更新到 %s）" % (
        len(jobs), len(rows["cn"]) + len(rows["hk"]), len(rows["cn"]), len(rows["hk"]), newest or "?"), []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", help="用本地 jobs.json，不下载")
    args = ap.parse_args()
    print(run(pool.load_config(), args.file)[0])


if __name__ == "__main__":
    sys.exit(main() or 0)
