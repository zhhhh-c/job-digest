"""开机自启动开关：任务计划里那个任务启没启用就是开关本身。任务计划全是假的（见 conftest 的 FakeTasks）。"""
import os
import sys
import json

import pytest

nt = pytest.mark.skipif(os.name != "nt", reason="面板和任务计划只有 Windows 有")


@nt
def test_toggle_enables_and_disables_same_task(cfg):
    import register_task as R
    assert R.autostart_state() is True
    assert R.set_autostart(False) is False and R.autostart_state() is False
    n = len([c for c in R.schtasks.calls if c[0] == "/Change"])
    R.set_autostart(False)                                                        # 已经关着：不重复动
    assert len([c for c in R.schtasks.calls if c[0] == "/Change"]) == n
    assert R.set_autostart(True) is True and R.autostart_state() is True
    assert not [c for c in R.schtasks.calls if c[0] == "/Delete"]                 # 只停用，不删


@nt
def test_missing_task_counts_as_off_and_on_creates_it(cfg):
    import register_task as R
    R.schtasks.on.clear()
    assert R.autostart_state() is False
    R.set_autostart(False)
    assert not R.schtasks.on                                                      # 本来就没有：关 = 什么都不做
    R.set_autostart(True)
    assert R.schtasks.on == {"JobDigest-Panel": True}


@nt
def test_register_again_keeps_it_off(cfg, monkeypatch):
    import register_task as R
    R.set_autostart(False)
    monkeypatch.setattr(sys, "argv", ["register_task.py"])
    assert R.main() == 0
    assert R.schtasks.on == {"JobDigest-Push": True, "JobDigest-Panel": False, "JobDigest-Nudge": True}


@nt
def test_failure_is_reported_but_other_settings_saved(proj, cfg, monkeypatch):
    import panel_settings
    import register_task as R
    real = R.schtasks
    monkeypatch.setattr(R, "schtasks", lambda op, *a: (1, "拒绝访问") if op == "/Change" else real(op, *a))
    with pytest.raises(ValueError, match="拒绝访问"):
        panel_settings.save({"skip_cantonese": True, "autostart": False})
    c = json.load(open(os.path.join(proj, "config.json"), encoding="utf-8"))
    assert c["skip_need_cantonese"] is True and "autostart" not in c


def test_settings_only_touch_task_when_asked(cfg):
    import panel_settings
    import register_task as R
    v = panel_settings.save({"skip_cantonese": True})
    assert not [c for c in R.schtasks.calls if c[0] in ("/Change", "/Create")]
    assert v["autostart"] is (True if os.name == "nt" else None)                  # 不是 Windows：页面上不显示这一项


@nt
def test_nudge_does_not_start_panel_when_autostart_off(cfg, monkeypatch):
    pytest.importorskip("win32clipboard")
    import types
    import apply_popup as ap
    import register_task as R
    started = []
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(create_window=lambda *a, **k: started.append(1)))
    # 假装没有别的面板在跑（开发机上真的面板可能开着）
    k = types.SimpleNamespace(CreateMutexW=lambda *a: 1, GetLastError=lambda: 0)
    monkeypatch.setattr(ap.ctypes, "windll", types.SimpleNamespace(kernel32=k))
    monkeypatch.setattr(sys, "argv", ["apply_popup.py", "--nudge"])
    R.set_autostart(False)
    assert ap.main() == 0 and not started
