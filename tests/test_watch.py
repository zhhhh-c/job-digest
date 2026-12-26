"""关注公司查岗：适配器解析（假网页，不联网）、某家查失败 / 只查一家时别丢别家的岗位。"""
import os
import sys
import json

import pytest

from conftest import write_json

SEARCH = """
<span id="tile-search-results-label">Showing 1 to 3 of 3 Jobs</span>
<a href="/emergingtalent/job/Central-Investment-Banking-Graduate-Hong/1371/" class="jobTitle-link">Investment Banking - Graduate</a>
<a href="/emergingtalent/job/Central-Hang-Seng-Management-Trainee/1372/" class="jobTitle-link">Hang Seng Management Trainee (MT) Programme</a>
<a href="/emergingtalent/job/Central-Markets-Internship/1373/" class="jobTitle-link">Markets - Internship</a>
"""
DETAIL = "<p><b>Closing Date:</b> Mon Nov 30, 2026</p>"


def test_csbhtml_parses_brands_and_closing_date(proj, monkeypatch):
    import watch_hk
    pages = []

    def fake(url):
        pages.append(url)
        return SEARCH if "/search/" in url else DETAIL
    monkeypatch.setattr(watch_hk, "_get_html", fake)
    c = {"name": "汇丰 HSBC", "host": "apply.careers.hsbc.com", "path": "/emergingtalent",
         "locationsearch": "Hong Kong", "brands": {"Hang Seng": "恒生银行 Hang Seng"}}
    jobs = {j["key"]: j for j in watch_hk.csbhtml(c, [])}
    assert set(jobs) == {"1371", "1372", "1373"}
    assert jobs["1372"]["company"] == "恒生银行 Hang Seng" and "company" not in jobs["1371"]
    assert jobs["1371"]["deadline"] == "2026-11-30" and jobs["1371"]["type"] == "校招"
    assert jobs["1373"]["type"] == "实习" and jobs["1373"]["deadline"] == ""          # 实习不读详情页
    assert sum("/search/" in u for u in pages) == 1                                    # 一页就全了，不多翻


def test_moka_cities(proj):
    import watch_cn
    assert watch_cn._cities("Beijing, Shanghai, Shenzhen") == ["北京", "上海", "深圳"]
    assert watch_cn._cities("Shanghai Guangzhou, Guangdong Beijing") == ["北京", "上海", "广州"]
    assert watch_cn._cities("Hong Kong") == ["香港"] and watch_cn._cities("HK & Macau") == ["澳门"] and watch_cn._cities("Remote") == []


def test_moka_skips_quietly_without_playwright(proj, monkeypatch):
    import watch_cn
    import watch_hk
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    with pytest.raises(watch_hk.Skip):
        watch_cn.moka({"org": "pwc", "site": "1"}, [])


def _watchlist(proj, names):
    write_json(proj, "wl_test.json", {"companies": [{"name": n, "system": n, "industry": ""} for n in names]})


def _job(key, title="Graduate Programme 2027"):
    return {"key": key, "title": title, "type": "校招", "posted": "", "deadline": "", "locs": ["Hong Kong"],
            "url": "https://x.example/" + key}


def test_failed_or_skipped_company_keeps_old_rows(proj, cfg, monkeypatch):
    import pool
    import watch_hk
    _watchlist(proj, ["A", "B", "C"])
    c = dict(cfg, sources={"hk_watch": {"watchlist": "wl_test.json", "out": "data/hk_watch.csv"}})
    ok = {"A": lambda c, kw, want: [_job("a1")], "B": lambda c, kw, want: [_job("b1")],
          "C": lambda c, kw, want: [_job("c1")]}
    monkeypatch.setattr(watch_hk, "systems", lambda: ok)
    watch_hk.run(c)
    first = {r["id"]: r for r in pool.load_pool(os.path.join(proj, "data/hk_watch.csv"))}
    assert len(first) == 3

    def boom(c, kw, want):
        raise RuntimeError("网站挂了")

    def skip(c, kw, want):
        raise watch_hk.Skip("没装 Playwright")
    monkeypatch.setattr(watch_hk, "systems", lambda: dict(ok, B=boom, C=skip))
    msg, fails = watch_hk.run(c)
    rows = {r["id"]: r for r in pool.load_pool(os.path.join(proj, "data/hk_watch.csv"))}
    assert set(rows) == set(first)                                   # B 挂了、C 跳过：上次的岗位都还在
    assert len(fails) == 1 and "B" in fails[0] and "Playwright" in msg
    assert all(rows[k]["first_seen"] == first[k]["first_seen"] for k in rows)   # 不会被当成「新」再推


def test_only_flag_keeps_other_companies(proj, cfg, monkeypatch):
    import pool
    import watch_hk
    _watchlist(proj, ["A", "B"])
    c = dict(cfg, sources={"hk_watch": {"watchlist": "wl_test.json", "out": "data/hk_watch.csv"}})
    monkeypatch.setattr(watch_hk, "systems", lambda: {"A": lambda c, kw, want: [_job("a1")],
                                                      "B": lambda c, kw, want: [_job("b1")]})
    watch_hk.run(c)
    monkeypatch.setattr(watch_hk, "systems", lambda: {"A": lambda c, kw, want: [_job("a1"), _job("a2", "MT 2027")],
                                                      "B": lambda c, kw, want: []})
    watch_hk.run(c, only="A")
    rows = pool.load_pool(os.path.join(proj, "data/hk_watch.csv"))
    assert sorted(r["watch"] for r in rows) == ["A", "A", "B"]          # 只查 A，B 的岗位原样留着


def test_removed_company_rows_dropped(proj, cfg, monkeypatch):
    import pool
    import watch_hk
    _watchlist(proj, ["A", "B"])
    c = dict(cfg, sources={"hk_watch": {"watchlist": "wl_test.json", "out": "data/hk_watch.csv"}})
    monkeypatch.setattr(watch_hk, "systems", lambda: {"A": lambda c, kw, want: [_job("a1")],
                                                      "B": lambda c, kw, want: [_job("b1")]})
    watch_hk.run(c)
    _watchlist(proj, ["A"])                                             # 从关注名单里删了 B
    watch_hk.run(c)
    assert [r["watch"] for r in pool.load_pool(os.path.join(proj, "data/hk_watch.csv"))] == ["A"]


def test_watchlists_are_valid(proj):
    import watch_cn
    import watch_hk
    known = set(watch_cn.SYSTEMS)
    for f in ("watchlist_hk.json", "watchlist_cn.json"):
        comps = json.load(open(os.path.join(proj, f), encoding="utf-8"))["companies"]
        names = [x["name"] for x in comps]
        assert len(names) == len(set(names)), f + " 里公司重名"
        assert all(x["system"] in known for x in comps), [x for x in comps if x["system"] not in known]


# ───────────── Workday：按地点筛，少发请求 ─────────────

WD = {"name": "甲银行", "system": "workday", "host": "x.wd3.myworkdayjobs.com", "tenant": "x", "site": "Ext"}
FACETS = [{"facetParameter": "jobFamilyGroup", "values": [{"descriptor": "Hong Kong Desk", "id": "no"}]},
          {"facetParameter": "locationMainGroup", "values": [
              {"facetParameter": "locations", "values": [{"descriptor": "Hong Kong, China", "id": "city"}]},
              {"facetParameter": "Location_Country", "values": [{"descriptor": "Hong Kong", "id": "hk"},
                                                                {"descriptor": "Italy", "id": "it"}]}]}]


def _post(i, title, loc="2 Locations"):
    return {"externalPath": "/job/%d" % i, "title": title, "locationsText": loc, "postedOn": "Today"}


def _wd(monkeypatch, answer):
    import watch_hk
    asked = []

    def fake(url, body=None, timeout=40):
        asked.append((url, body))
        return answer(url, body)
    monkeypatch.setattr(watch_hk, "http_json", fake)
    monkeypatch.setattr(watch_hk, "WD_PAUSE", 0)
    return watch_hk, asked


def test_workday_filters_by_location_facet(proj, monkeypatch):
    posts = [_post(i, "Graduate Analyst %d" % i) for i in range(20)] + [_post(20, "Summer Internship"), _post(21, "Senior VP"),
                                                                        {"title": "没有详情页 Graduate"}]

    def answer(url, b):
        if not b["appliedFacets"]:
            return {"facets": FACETS, "jobPostings": [_post(99, "Graduate, Milan", "Milan")]}
        assert b["appliedFacets"] == {"Location_Country": ["hk"]}            # 国家那一栏优先于城市
        return {"jobPostings": posts[b["offset"]:b["offset"] + 20]}
    w, asked = _wd(monkeypatch, answer)
    jobs = w.workday(WD, ["Graduate", "Trainee"])
    assert len(asked) == 3                                                    # 1 次看地点 + 2 页，不再逐个开详情
    assert len(jobs) == 21 and "/job/99" not in {j["key"] for j in jobs} and "/job/21" not in {j["key"] for j in jobs}


def test_workday_no_hk_or_no_facet(proj, monkeypatch):
    italy = [{"facetParameter": "Location_Country", "values": [{"descriptor": "Italy", "id": "it"}]}]
    w, asked = _wd(monkeypatch, lambda u, b: {"facets": italy, "jobPostings": []})
    assert w.workday(WD, ["Graduate"]) == [] and len(asked) == 1              # 现在没有香港岗：问一次就够

    def answer(url, b):                                                       # 没有地点栏：退回关键词 + 核对地点
        if b is None:
            return {"jobPostingInfo": {"location": "Singapore", "additionalLocations": ["Hong Kong"]}}
        return {"facets": [], "jobPostings": [_post(1, "Graduate A"), _post(2, "Graduate B", "London")] if b["searchText"] else []}
    w, asked = _wd(monkeypatch, answer)
    assert [j["key"] for j in w.workday(WD, ["Graduate"])] == ["/job/1"]


def test_blocked_halfway_keeps_new_and_old(proj, cfg, monkeypatch):
    """翻到第 2 页被拦：第 1 页的新岗位收下，上次查到的也留着，同时照样算「没查全」。"""
    import pool
    import watch_hk
    write_json(proj, "wl_test.json", {"companies": [WD]})
    c = dict(cfg, sources={"hk_watch": {"watchlist": "wl_test.json", "out": "data/hk_watch.csv"}})
    page1 = [[_post(1, "Graduate old")]]

    def answer(url, b):
        if not b["appliedFacets"]:
            return {"facets": FACETS}
        if b["offset"]:
            raise watch_hk.Blocked()
        return {"jobPostings": page1[0]}
    _wd(monkeypatch, answer)
    monkeypatch.setattr(watch_hk, "systems", lambda: {"workday": watch_hk.workday})
    assert watch_hk.run(c)[1] == []
    page1[0] = [_post(i, "Graduate new %d" % i) for i in range(2, 22)]
    msg, fails = watch_hk.run(c)
    rows = pool.load_pool(os.path.join(proj, "data/hk_watch.csv"))
    assert len(rows) == 21 and len({r["id"] for r in rows}) == 21
    assert len(fails) == 1 and "官网拦了自动程序" in fails[0]


def test_wall_page_means_blocked(proj, monkeypatch):
    """429 / 安全检查页 = 被拦：报「官网拦了自动程序」；维护页另说；普通 404 照旧抛出去。"""
    import io
    import urllib.error
    import watch_hk

    def http(code, page):
        def f(req, timeout=0):
            raise urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(page.encode()))
        monkeypatch.setattr(watch_hk.urllib.request, "urlopen", f)
    http(403, "<script>window._cf_chl_opt = {}</script>")
    with pytest.raises(watch_hk.Blocked):
        watch_hk.http_json("https://x.example")
    http(302, "<title>Unplanned Outage</title>")
    with pytest.raises(RuntimeError, match="维护"):
        watch_hk.http_json("https://x.example")
    http(404, "nope")
    with pytest.raises(urllib.error.HTTPError):
        watch_hk.http_json("https://x.example")


def test_short_err(proj):
    import watch_hk
    assert watch_hk.short_err(Exception("Page.wait_for_selector: Timeout 45000ms exceeded.\nCall log:\n")) == "网页打不开（超时）"
    assert watch_hk.short_err(Exception("<urlopen error [Errno 11001] getaddrinfo failed>")) == "连不上网"


def test_unreachable_after_days_in_a_row(proj, cfg):
    import datetime
    import watch_hk
    d = [(datetime.date.today() - datetime.timedelta(days=n)).isoformat() for n in range(4)]
    b = dict(WD, name="乙银行")
    watch_hk.record_status([WD, b], {"甲银行": "官网拦了自动程序", "乙银行": "超时"}, d[3])
    watch_hk.record_status([WD, b], {"甲银行": "官网拦了自动程序"}, d[2])                # 乙第二天就好了
    assert watch_hk.unreachable() == []                                                # 才两天，先不吵
    watch_hk.record_status([WD, b], {"甲银行": "官网拦了自动程序", "乙银行": "连不上网"}, d[1])
    got = watch_hk.unreachable()
    assert [x["name"] for x in got] == ["甲银行"] and got[0]["since"] == d[3]
    assert got[0]["url"] == "https://x.wd3.myworkdayjobs.com/Ext"
    watch_hk.record_status([WD], {}, d[0])
    assert watch_hk.unreachable() == []                                                # 查到了就清掉


def test_every_watched_company_has_a_home_url(proj):
    import watch_hk
    for f in ("watchlist_hk.json", "watchlist_cn.json"):
        for c in json.load(open(os.path.join(proj, f), encoding="utf-8"))["companies"]:
            assert watch_hk.home_url(c).startswith("https://"), c["name"]
