"""网页版（docs/index.html）：自带的数据没过时、没混进个人的东西；筛选结果跟电脑版一致；手机上点一遍。"""
import os
import re
import sys
import json

import pytest

from conftest import days, row, write_json, write_rows
from test_import_and_refresh import _cr

DIRS = ["管培", "风控合规", "审计税务", "数据分析"]


def test_rules_up_to_date(proj, cfg):
    """改了 presets/商科.json 或示例配置的排除词，要重跑 tools/build_web.py。"""
    import build_web
    _, d = build_web.read()
    for k, v in build_web.rules().items():
        assert d[k] == v, "网页版的「%s」过时了：跑一次 python tools/build_web.py" % k


def test_only_public_jobs(proj, cfg):
    import build_web
    s, d = build_web.read()
    assert d["hk"] and all(r["id"].startswith(("hkc-", "w-")) and r["u"].startswith("http") for r in d["hk"])
    assert len(set(r["id"] for r in d["hk"])) == len(d["hk"])
    assert not re.search(r"[A-Z]:[/\\\\]", s)                                       # 没有本机路径


def test_hk_rows(proj, cfg):
    """手动补录的不进网页；过期的不要；人工名单的岗位又被自动查到 → 日期更新到查岗那天。"""
    import build_web
    write_rows(proj, "data/hk_watch.csv", [
        row("w-1", "甲", "Graduate Programme", url="https://x.example/1"),
        row("w-2", "甲", "Graduate Programme 2027", days(-1), "https://x.example/2"),
        row("w-3", "BDO 香港", "Associate (2027 Intake) - Assurance / Tax / Risk Advisory / Audit Analytics", url="https://x.example/3")])
    write_rows(proj, "data/manual_hk.csv", [row("m-hk-1", "乙", "Trainee", url="https://x.example/9")])
    rows, newest = build_web.hk_rows()
    ids = [r["id"] for r in rows]
    assert "w-1" in ids and not {"w-2", "w-3", "m-hk-1"} & set(ids)
    assert newest == days(0) and [r["at"] for r in rows if r["id"] == "hkc-002"] == [days(0)]
    os.remove(os.path.join(proj, "data/hk_watch.csv"))


def _w(rid, co, title, **k):
    """网页里的一条香港岗位。"""
    return dict({"id": rid, "co": co, "ti": title, "ci": "香港", "dl": "", "dt": "", "u": "https://x.example/" + rid, "ty": "校招",
                 "ind": "", "tags": ["管培"], "at": days(-3), "sc": 60, "note": "", "f": [], "j": 1}, **k)


def test_unseen_company_keeps_its_jobs(proj, cfg):
    """这次没查成的公司：岗位沿用、日期停在上次；过期的、太久没确认的不要；查成了的公司，下架的就撤掉。"""
    import build_web
    old = [_w("w-a", "被拦的", "Graduate A", f=["粤语"]), _w("w-b", "被拦的", "Graduate B", dl=days(-1)), _w("w-c", "被拦的", "Graduate C", at=days(-61)),
           _w("w-d", "查成的", "Graduate D"), _w("w-e", "查成的", "Graduate E")]
    write_rows(proj, "data/hk_watch.csv", [dict(row("w-e", "查成的", "Graduate E", url="https://x.example/w-e"), watch="查成的")])
    write_rows(proj, "data/cn_watch_hk.csv", [])
    rows, newest = build_web.hk_rows(old=old, unseen={"被拦的"})
    got = {r["id"]: r for r in rows if r["id"].startswith("w-")}
    assert set(got) == {"w-a", "w-e"} and newest == days(0)
    assert got["w-a"]["at"] == days(-3) and got["w-a"]["f"] == ["粤语"] and got["w-e"]["at"] == days(0) and got["w-e"]["j"] == 1
    # 本机沿用的旧岗位：日期只算到这家开始查不到那天
    write_json(proj, "data/watch_status.json", {"查成的": {"since": days(-5), "last": days(0)}})
    rows, _ = build_web.hk_rows(old=[], unseen=set())
    assert [r["at"] for r in rows if r["id"] == "w-e"] == [days(-5)]


def test_hand_list_keeps_date(proj, cfg):
    """人工名单的岗位哪天又查到过，之后那家查不到了，日期不会退回去。"""
    import build_web
    rows, _ = build_web.hk_rows(old=[_w("hkc-002", "BDO 香港", "x", at=days(-2))], unseen=set())
    assert [r["at"] for r in rows if r["id"] == "hkc-002"] == [days(-2)]


def test_read_jds_only_once(proj, cfg, monkeypatch):
    import build_web
    import jd_flags
    asked = []
    monkeypatch.setattr(jd_flags, "jd_text", lambda u: asked.append(u) or ("Fluent Cantonese is required." if "new" in u else ""))
    rows = [_w("w-read", "甲", "a"), _w("w-new", "甲", "b", j=""), _w("w-bad", "甲", "c", j=""), _w("w-wait", "甲", "d", j=days(-1)), _w("w-again", "甲", "e", j=days(-3)),
            _w("w-wall", "被拦的", "f", j="")]
    assert build_web.read_jds(rows, {"被拦的"}) == (1, 3)
    assert sorted(asked) == ["https://x.example/w-again", "https://x.example/w-bad", "https://x.example/w-new"]
    assert [(r["f"], r["j"]) for r in rows] == [([], 1), (["粤语"], 1), ([], days(0)), ([], days(-1)), ([], days(0)), ([], "")]


def test_fetch(proj, cfg, monkeypatch):
    """--fetch：没查成的公司报上来；一家都没查成就停下，不动网页。"""
    import build_web
    import watch_hk
    import watch_cn
    page = open(build_web.PAGE, encoding="utf-8").read()
    fake = {k: lambda c, kw, want=None: [] for k in list(watch_hk.SYSTEMS) + ["hotjob", "citics"]}
    monkeypatch.setattr(watch_hk, "systems", lambda: fake)
    monkeypatch.setattr(watch_cn, "SYSTEMS", {})
    assert build_web.fetch() == build_web._names("watchlist_cn.json")
    monkeypatch.setattr(watch_hk, "systems", lambda: {})
    with pytest.raises(SystemExit):
        build_web.fetch()
    assert open(build_web.PAGE, encoding="utf-8").read() == page


def _py_ids(cfg, proj, jobs):
    """电脑版筛出来的（公司 + 标题）。"""
    import pool
    import import_campus
    p = os.path.join(proj, "jobs_test.json")
    json.dump(jobs, open(p, "w", encoding="utf-8"), ensure_ascii=False)
    import_campus.run(cfg, p)
    c = json.load(open(os.path.join(proj, "config.json"), encoding="utf-8"))
    ex = json.load(open(os.path.join(proj, "config.example.json"), encoding="utf-8"))
    c.update(directions=DIRS, allowed_cities=["深圳", "上海"], pool_path=["data/campus_cn.csv"], pool_path_hk=["data/campus_hk.csv"],
             auto_pool_files=False, exclude_title=ex["exclude_title"], exclude_title_hk=ex["exclude_title_hk"])
    write_json(proj, "config.json", c)
    d = pool.select(pool.load_config())
    return sorted((k, r["company"], r["title"]) for k in ("hk", "cn") for r in d[k]["alive_rows"])


@pytest.fixture
def page(proj):
    api = pytest.importorskip("playwright.sync_api", reason="要装 Playwright")
    import pathlib
    with api.sync_playwright() as p:
        b = p.chromium.launch()
        c = b.new_context(viewport={"width": 390, "height": 844}, accept_downloads=True)
        pg, errors = c.new_page(), []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.url_file = pathlib.Path(proj, "docs", "index.html").as_uri()
        yield pg
        b.close()
    assert not errors, errors


def serve(pg, jobs, fail=False):
    pg.route(re.compile("^https?://"), lambda r: r.abort())
    if not fail:
        pg.route("**/campus-recruitment*/**/jobs.json", lambda r: r.fulfill(
            body=json.dumps(jobs, ensure_ascii=False), content_type="application/json", headers={"Access-Control-Allow-Origin": "*"}))


JOBS = [_cr(), _cr(公司名称="乙", 投递方式="文中扫码投递简历", 截止时间=days(3).replace("-", "/")),
        _cr(公司名称="丙", 工作地点=["香港", "深圳"]), _cr(公司名称="丁", 工作地点=["北京", "上海", "深圳", "香港"]),
        _cr(公司名称="戊", 批次=["暑期实习"]), _cr(公司名称="过期", 截止时间=days(-1).replace("-", "/")),
        _cr(公司名称="太旧", 更新时间=days(-200).replace("-", "/")), _cr(公司名称="别的届", 招聘对象=["2028届"]),
        _cr(公司名称="己", 招聘岗位="风险管理岗、审计岗、前端开发工程师、行政岗、厨师"), _cr(公司名称="庚", 招聘岗位="管培生（前端开发工程师方向）"),
        _cr(公司名称="辛", 招聘岗位="KYC Analyst"), _cr(公司名称="壬", 招聘岗位="skycredits 工程师"), _cr(公司名称="癸", 工作地点=["兰州"]),
        _cr(公司名称="<img src=x onerror=alert(1)>", 招聘岗位="管培生 <b>x</b>")]


@pytest.mark.ui
def test_same_result_as_desktop(proj, cfg, page):
    want = _py_ids(cfg, proj, JOBS)
    serve(page, JOBS)
    page.goto(page.url_file)
    got = page.evaluate("""([jobs, dirs]) => { Object.assign(JD.S, {dirs, cities: ["深圳", "上海"], hk: true, yue: true, intern: false});
        return JD.wanted(JD.convert(jobs)).map(r => [r.k, r.co, r.ti]) }""", [JOBS, DIRS])
    assert sorted(map(tuple, got)) == want and len(want) == 7


@pytest.mark.ui
def test_flow(proj, cfg, page):
    """选方向 → 出名单 → 投好了 → 刷新还记得；不想投 → 换一家；截止日进日历。"""
    serve(page, JOBS)
    page.goto(page.url_file)
    assert page.locator("[data-a=start]").is_disabled()
    for x in ("管培", "风控合规"):
        page.click('[data-a=dir][data-v="%s"]' % x)
    page.click('[data-a=city][data-v="广州"]')                                    # 取消广州
    page.click("[data-a=start]")
    page.wait_for_selector(".card")
    cards = page.locator('.card[data-id^="c|"]')
    n = page.locator(".card").count()
    assert "乙" in cards.first.inner_text() and "还剩 3 天" in page.inner_text("#app")
    assert page.locator("#app img").count() == 0                                   # 表里的文字不会被当成网页代码
    first = page.locator('.card[data-id^="c|乙"]')
    with page.expect_download() as dl:
        first.locator("[data-a=cal]").click()
    text = open(dl.value.path(), encoding="utf-8", newline="").read()
    assert "DTSTART;VALUE=DATE:" + days(3).replace("-", "") in text and "TRIGGER:-PT14H" in text
    assert all(len(x.encode("utf-8")) <= 75 for x in text.split("\r\n"))
    first.locator("[data-a=skip]").click()
    assert page.locator('.card[data-id^="c|乙"]').count() == 0 and page.locator(".card").count() == n
    c = page.locator('.card[data-id^="c|"]').first
    rid = c.get_attribute("data-id")
    c.locator("[data-a=done]").click()
    page.reload()
    page.wait_for_selector(".card.done")
    assert page.locator(".card.done").get_attribute("data-id") == rid
    page.click("nav [data-tab=done]")
    assert "投了 1 家" in page.inner_text("h1")
    page.click("[data-a=undo]")
    assert "投了 0 家" in page.inner_text("h1")


@pytest.mark.ui
def test_last_seen_date(proj, cfg, page):
    """香港岗位好几天没再确认过：卡片上写上次查到的日期；太久了改成 🕰。"""
    serve(page, [])
    page.goto(page.url_file)
    show = lambda **k: page.evaluate("r => JD.card(r, true)", dict(_w("w-1", "甲", "Graduate"), **dict(k, k="hk")))
    assert "查到时还在招" not in show(at=days(-2)) and "的信息，先看" not in show(at=days(-2))
    assert days(-3)[5:] + " 查到时还在招" in show(at=days(-3))
    assert "🕰 " + days(-50)[5:] in show(at=days(-50)) and "查到时还在招" in show(at=days(-50), dl=days(5))


@pytest.mark.ui
def test_ask_ai_and_offline(proj, cfg, page):
    """校招表下载不了：香港岗位照样能看，并说清楚原因；「问 AI」把岗位写进问题里。"""
    serve(page, [], fail=True)
    page.goto(page.url_file)
    page.click('[data-a=dir][data-v="管培"]')
    page.click("[data-a=start]")
    page.wait_for_selector(".card")
    assert "没下载下来" in page.inner_text("#app")
    co = page.locator(".card .co").first.inner_text()
    page.locator(".card [data-a=ask]").first.click()
    page.click("[data-a=ask-fit]")
    t = page.inner_text("#sheet pre")
    assert co in t and "不要编" in t and "【我的简历】" in t
    page.keyboard.press("Escape")
    assert page.locator("#sheet").count() == 0
