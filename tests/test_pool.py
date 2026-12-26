"""排岗位：方向、类型、城市、过期、重复、已投、手动补录 / 学校推荐的特殊规则。"""
import os
import datetime

from conftest import days, row, write_json, write_rows

NOW = datetime.date.today()


def sel(cfg):
    import pool
    return pool.select(cfg, NOW)


def hk_ids(cfg):
    return [r["id"] for r in sel(cfg)["hk"]["alive_rows"]]


def test_directions_type_and_expiry(proj, cfg):
    write_rows(proj, "data/test_hk.csv", [
        row("w-mt", "甲银行", "Management Trainee Programme 2027", days(20)),
        row("w-audit", "乙会计师行", "Audit Associate - Graduate", days(20)),
        row("w-it", "丙公司", "Product Designer", days(20)),                        # 方向对不上
        row("w-intern", "甲银行", "Summer Internship 2027", days(20), typ="实习"),   # 默认不推实习
        row("w-old", "丁银行", "Management Trainee", days(-1)),                    # 已过截止
    ])
    d = sel(cfg)
    assert sorted(r["id"] for r in d["hk"]["alive_rows"]) == ["w-audit", "w-mt"]
    drop = d["stats"]["drop"]
    assert drop["方向不符"] == 1 and drop["岗位类型"] == 1 and drop["已过截止"] == 1


def test_nodir_mentions_soon_closing(proj, cfg):
    write_rows(proj, "data/test_hk.csv", [
        row("w-it", "丙公司", "Product Designer", days(3)),
        row("w-it2", "丙公司", "UX Designer", days(60)),
    ])
    d = sel(cfg)
    assert [r["id"] for r in d["hk"]["nodir"]] == ["w-it"]     # 方向没对上、但快截止的：简报里提一句


def test_dedupe_same_title_and_same_url(proj, cfg):
    write_rows(proj, "data/test_hk.csv", [
        row("w-1", "甲银行", "Management Trainee Programme", days(10), "https://x.example/job/1"),
        row("w-2", "甲银行", "Graduate Programme - Audit", days(10), "https://x.example/job/2"),
    ])
    write_rows(proj, "data/manual_hk.csv", [
        row("m-hk-20261019-1", "甲银行", "management trainee programme", days(10)),            # 同公司同标题
        row("m-hk-20261019-2", "甲银行 Bank", "Audit Graduate", days(10), "https://x.example/job/2/"),  # 同链接
    ])
    ids = hk_ids(cfg)
    assert len(ids) == 2 and sel(cfg)["stats"]["drop"]["重复"] == 2


def test_applied_elsewhere_counts_for_same_job(proj, cfg):
    write_rows(proj, "data/test_hk.csv", [row("w-1", "甲银行", "Management Trainee", days(10), "https://x.example/1")])
    write_rows(proj, "data/manual_hk.csv", [row("m-hk-20261019-1", "甲银行", "Management Trainee", days(10))])
    write_json(proj, "state.json", {"applied_ids": ["m-hk-20261019-1"]})
    import pool
    c = pool.load_config()
    assert hk_ids(c) == []                                        # 手动那条投过了，自动查到的同一个也别再推
    assert sel(c)["stats"]["drop"]["已投"] == 2


def test_manual_bypasses_rules_school_bypasses_directions(proj, cfg):
    write_rows(proj, "data/manual_hk.csv", [row("m-hk-20261019-1", "某科技", "Software Engineer", days(10), typ="实习")])
    write_rows(proj, "data/school_hk.csv", [
        row("s-hk-20261019-1", "某公司", "Product Designer", days(10)),
        row("s-hk-20261019-2", "某公司", "Summer Intern", days(10), typ="实习"),
    ])
    ids = hk_ids(cfg)
    assert "m-hk-20261019-1" in ids                               # 手动补录：类型 / 方向都不管
    assert "s-hk-20261019-1" in ids and "s-hk-20261019-2" not in ids   # 学校推荐：不看方向，类型照筛


def test_links_from_panel_override_pool(proj, cfg):
    write_rows(proj, "data/manual_hk.csv", [row("m-hk-20261019-1", "某公司", "Graduate Programme", days(10))])
    write_json(proj, "state.json", {"links": {"m-hk-20261019-1": "https://apply.example/1"}})
    import pool
    r = sel(pool.load_config())["hk"]["alive_rows"][0]
    assert r["apply_url"] == "https://apply.example/1"


def test_config_auto_created_from_example(proj, cfg):
    import os
    import jdlib
    import pool
    os.remove(jdlib.CFG_PATH)
    c = pool.load_config()                                        # 新用户忘了复制示例配置：照示例建一份
    assert os.path.exists(jdlib.CFG_PATH) and c.get("directions")


def _rolling(cfg, now=None, **state):
    import pool
    d = pool.select(dict(cfg, daily_quota_hk=2, **state), now)
    return [r["id"] for r in d["hk"]["today"]], d


def test_repeated_jobs_rotate(proj, cfg):
    """没有截止日的岗位连着推了 3 天没动，就换别的上来；同一天里名单不变；有截止日的不受影响。"""
    import push
    write_rows(proj, "data/test_hk.csv", [
        row("w-%d" % i, "公司%d" % i, "Management Trainee Programme %d" % i, score=90 - i, url="https://x.example/%d" % i)
        for i in range(5)])
    shown, seen = {}, []
    for back in range(8, 0, -1):
        day = datetime.date.today() - datetime.timedelta(days=back)
        ids, d = _rolling(cfg, day, shown=shown)
        shown = push.mark_shown(d, day.isoformat(), shown)
        assert _rolling(cfg, day, shown=shown)[0] == ids                    # 推完当天再看，还是这几家
        seen.append(ids)
    assert seen[0] == seen[1] == seen[2] == ["w-0", "w-1"]
    assert seen[3] == seen[5] == ["w-2", "w-3"] and seen[6][0] == "w-4"
    assert _rolling(dict(cfg, repeat_days=0), shown=shown)[0] == ["w-0", "w-1"]      # 设 0 = 不轮换


def test_one_company_does_not_fill_the_day(proj, cfg):
    """一家挂了好几个岗、分数又高：先每家上一个，再轮到它的第二个。"""
    write_rows(proj, "data/test_hk.csv", [
        row("w-a%d" % i, "大公司（香港）" if i % 2 else "大公司(香港)", "Management Trainee Programme %d" % i, score=90,
            url="https://x.example/a%d" % i) for i in range(4)]
        + [row("w-b", "小公司", "Management Trainee Programme", score=50, url="https://x.example/b")])
    ids, d = _rolling(cfg)
    assert ids == ["w-a0", "w-b"]
    assert [r["id"] for r in d["hk"]["ranked"]] == ["w-a0", "w-b", "w-a1", "w-a2", "w-a3"]


def test_stale_info_goes_last_and_is_labelled(proj, cfg):
    import push
    old = os.path.join(proj, "data/test_hk.csv")
    write_rows(proj, "data/test_hk.csv", [
        row("9", "旧库公司", "Management Trainee Programme", score=99, url="https://x.example/9"),
        row("10", "旧库有截止", "Management Trainee Programme B", days(30), url="https://x.example/10")])
    long_ago = (datetime.date.today() - datetime.timedelta(days=94)).isoformat()
    open(old + ".date", "w").write(long_ago)
    try:
        write_rows(proj, "data/hk_watch.csv", [row("w-1", "新公司", "Management Trainee Programme", score=10, url="https://x.example/1")])
        ids, d = _rolling(cfg)
        assert ids == ["w-1", "9"]                                          # 分再高，旧信息也排在新的后面
        rows = {r["id"]: r for r in d["hk"]["alive_rows"]}
        assert rows["9"]["_stale"].isoformat() == long_ago
        assert not rows["w-1"].get("_stale") and not rows["10"].get("_stale")    # 有截止日的不用猜
        msg = push.build_message(d, cfg, datetime.datetime.now(), dry=True)
        assert "🕰 %s 的信息" % long_ago[5:] in msg and "有 1 个岗位的信息停在" in msg
    finally:
        os.remove(old + ".date")


def test_write_waits_for_locked_file(proj, monkeypatch):
    import jdlib
    n = []

    def busy(a, b):
        n.append(1)
        if len(n) < 3:
            raise PermissionError("拒绝访问")
    monkeypatch.setattr(jdlib.os, "replace", busy)
    monkeypatch.setattr(jdlib.time, "sleep", lambda s: None)
    jdlib.replace_file("a", "b")
    assert len(n) == 3


def test_exclude_word_only_kills_its_own_job(proj, cfg):
    """一条公告列了好几个岗位：排除词只去掉它自己那个，剩下的还对口就留着。"""
    import pool
    write_rows(proj, "data/manual_cn.csv", [
        row("c-1", "甲", "管培生、财务岗、前端开发工程师", city="深圳"),
        row("c-2", "乙", "管培生（前端开发工程师方向）", city="深圳"),                      # 就一个岗位：照旧排除
        row("c-3", "丙", "后端开发工程师、算法工程师、机械工程师", city="深圳"),              # 剩下的不对口
        row("c-4", "丁银行", "后端开发工程师、算法工程师、机械工程师", city="深圳", tags="管培;金融"),
        row("c-5", "戊", "前端开发工程师 管培生 财务岗", city="深圳"),                       # 空格隔开的也算
        row("c-6", "己", "管培生、财务岗、前端开发工程师", city="兰州")])
    d = pool.select(pool.load_config())["cn"]
    assert sorted(r["company"] for r in d["alive_rows"]) == ["戊", "甲"]
    assert d["drop"]["标题排除"] == 4
