"""导入岗位清单（AI 回的 JSON）→ 分池、查重、存进去；刷新数据源的锁。"""
import os
import json
import time
import datetime

import pytest

from conftest import days, row, write_rows

AI_REPLY = """好的，这是整理好的清单：
```json
[
 {"company": "汇丰 HSBC", "title": "Graduate Programme 2027", "deadline": "%s", "url": "https://x.example/1", "type": "校招"},
 {"company": "某券商", "title": "暑期实习生", "deadline": "", "url": "", "type": "实习", "city": "深圳"},
 {"company": "甲银行", "title": "Management Trainee", "deadline": "2020-01-01", "url": ""},
 {"title": "没有公司名的不要"}
]
```""" % days(20)


def test_from_json_and_plan(proj, cfg):
    import import_list
    write_rows(proj, "data/test_hk.csv", [row("hkc-1", "汇丰 HSBC", "Graduate Programme 2027", days(20))])
    items = import_list.recognize(AI_REPLY)
    assert [x["company"] for x in items] == ["汇丰 HSBC", "某券商", "甲银行"]
    assert items[1]["type"] == "实习"
    p = {x["company"]: x for x in import_list.plan(items, cfg)}
    assert p["汇丰 HSBC"]["why"] == "已在池子里" and p["汇丰 HSBC"]["dup"]["id"] == "hkc-1"
    assert p["某券商"]["pool"] == "cn" and p["某券商"]["pick"] is False      # 实习：按规则默认不勾
    assert p["甲银行"]["why"] == "已过截止日"


def test_save_numbers_continue(proj, cfg):
    import import_list
    items = [{"company": "A", "title": "MT", "deadline": "", "url": "", "type": "校招", "pick": True, "pool": "hk"}]
    a = import_list.save(items, "测试", prefix="m")
    b = import_list.save(items, "测试", prefix="m")
    head = "m-hk-%s-" % datetime.date.today().strftime("%Y%m%d")
    assert a[0]["id"] == head + "1" and b[0]["id"] == head + "2"
    s = import_list.save(items, "学校邮件", prefix="s")
    assert s[0]["id"].startswith("s-hk-") and os.path.exists(os.path.join(proj, "data/school_hk.csv"))


def test_refresh_lock(proj, cfg):
    import refresh
    a = refresh._lock()
    assert a and refresh._lock() is None                  # 别的进程在刷：这边直接用现有数据
    old = time.time() - 3600
    os.utime(a, (old, old))                               # 锁放了一小时没删（进程被杀）：当它失效
    b = refresh._lock()
    assert b
    os.remove(b)


def test_due_any_only_enabled_sources(proj, cfg):
    import refresh
    assert refresh.due_any(cfg) is False                  # 测试配置里全关了
    c = dict(cfg, sources=dict(cfg["sources"], hk_watch={"enabled": True}))
    assert refresh.due_any(c) is True                     # 开了、又从没刷过


def _cr(**kw):
    r = {"公司名称": "甲银行", "行业大类": ["金融业"], "企业性质": ["外企"], "工作地点": ["深圳"], "官方公告": "https://mp.weixin.qq.com/s/abc",
         "更新时间": days(-5).replace("-", "/"), "招聘岗位": "管理培训生", "截止时间": "招满为止", "是否需要笔试": ["含免笔试"],
         "投递方式": "https://x.example/apply", "备注/提示": "", "招聘对象": ["2026届", "2027届"], "批次": ["秋招"], "工作地点文本": ""}
    return dict(r, **kw)


def test_campus_convert(proj, cfg):
    import import_campus
    blank = {k: "" for k in _cr()}
    out = import_campus.convert([
        dict(blank, 公司名称="筛选前必看-点这里", 招聘岗位="筛选前必看-点这里"), blank,
        _cr(),
        _cr(更新时间=days(-40).replace("-", ".")),                                       # 同一个岗位的旧登记：只留新的
        _cr(公司名称="乙", 投递方式="文中扫码投递简历", 截止时间=days(9).replace("-", "/")),
        _cr(公司名称="丙", 工作地点=["香港", "深圳"]),
        _cr(公司名称="丁", 工作地点=["北京", "上海", "深圳", "香港"]),
        _cr(公司名称="戊", 批次=["暑期实习", "实习"]),
        _cr(公司名称="过期", 截止时间=days(-1).replace("-", "/")),
        _cr(公司名称="太旧", 更新时间=days(-200).replace("-", "/")),
        _cr(公司名称="别的届", 招聘对象=["2028届"]),
    ], cfg)
    cn = {r["company"]: r for r in out["cn"]}
    assert set(cn) == {"甲银行", "乙", "丁", "戊"} and len(out["cn"]) == 4
    assert [r["company"] for r in out["hk"]] == ["丙"]                                    # 城市一长串的不算香港岗
    assert cn["甲银行"]["first_seen"] == days(-5) and cn["甲银行"]["apply_url"] == "https://x.example/apply"
    assert cn["甲银行"]["type"] == "校招" and cn["戊"]["type"] == "实习"
    assert cn["乙"]["deadline"] == days(9)
    assert cn["乙"]["apply_url"] == "https://mp.weixin.qq.com/s/abc" and "文中扫码" in cn["乙"]["reasons"]   # 没网址就给公告


def test_campus_run_and_pool(proj, cfg):
    """导入后自动进池子（config 里没写这个文件也行），排在旧岗位库前面；格式变了就不覆盖上次的。"""
    import pool
    import import_campus
    p = os.path.join(proj, "jobs_test.json")
    json.dump([_cr(), _cr(公司名称="丙", 工作地点=["香港"])], open(p, "w", encoding="utf-8"), ensure_ascii=False)
    import_campus.run(cfg, p)
    c = pool.load_config()
    names = [os.path.basename(x) for x in c["pool_path"]]
    assert names.index("campus_cn.csv") == names.index("cn_watch.csv") + 1 and "campus_hk.csv" in "".join(c["pool_path_hk"])
    d = pool.select(c)
    assert "甲银行" in [r["company"] for r in d["cn"]["alive_rows"]] and "丙" in [r["company"] for r in d["hk"]["alive_rows"]]
    json.dump([{"name": "x"}], open(p, "w", encoding="utf-8"))
    with pytest.raises(RuntimeError, match="格式变了"):
        import_campus.run(cfg, p)
    assert len(pool.load_pool(os.path.join(proj, "data/campus_cn.csv"))) == 1
