#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
job-digest · 注册 / 刷新 Windows 任务计划（三个任务）

    JobDigest-Push    每天 schedule.push（默认 10:00）推简报
    JobDigest-Panel   登录后 30 秒起常驻状态栏（点开是面板）
    JobDigest-Nudge   每天 schedule.nudge（默认 10:40、16:00）把面板弹出来提醒

Python 路径、当前用户、仓库位置都是运行时取的，换电脑直接跑就行。
时间在 config.json 的 schedule 里改，改完重跑一次本脚本。

用法：
    python tools/register_task.py            注册（已存在则覆盖）
    python tools/register_task.py --show     看三个任务现在的状态
    python tools/register_task.py --run      立刻手动推一次简报
    python tools/register_task.py --remove   删掉三个任务
    python tools/register_task.py --autostart on|off
                                             开机自动打开状态栏：开 / 关（面板「设置」、托盘菜单里也能点）

开机自启动的开关就是 JobDigest-Panel 这个任务「启用 / 停用」，不另外存一份；关掉以后重跑本脚本也不会又打开。
"""
import io
import os
import re
import sys
import datetime
import subprocess
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import jdlib  # noqa: E402

BIN = os.path.dirname(sys.executable)
PY = os.path.join(BIN, "python.exe")
PYW = os.path.join(BIN, "pythonw.exe")
PANEL_TASK = "JobDigest-Panel"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0          # 面板是 pythonw 起的，不加这个会闪一下黑窗口

TEMPLATE = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Author>%(user)s</Author><Description>%(desc)s</Description></RegistrationInfo>
  <Principals><Principal id="Author"><UserId>%(sid)s</UserId><LogonType>InteractiveToken</LogonType></Principal></Principals>
  <Settings>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <RestartOnFailure><Count>3</Count><Interval>PT10M</Interval></RestartOnFailure>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>%(limit)s</ExecutionTimeLimit>
  </Settings>
  <Triggers>%(trigger)s</Triggers>
  <Actions Context="Author"><Exec><Command>%(cmd)s</Command><Arguments>%(args)s</Arguments><WorkingDirectory>%(cwd)s</WorkingDirectory></Exec></Actions>
</Task>"""


def daily(hhmm):
    return ("<CalendarTrigger><StartBoundary>%sT%s:00</StartBoundary>"
            "<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>"
            % ((datetime.date.today() + datetime.timedelta(days=1)).isoformat(), hhmm))
    # 起点放明天：放今天的话，已经过去的时间点可能被「错过就补跑」立刻触发一次


def current_sid():
    out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, creationflags=NO_WINDOW).stdout
    return out.decode("mbcs", "replace").strip().split(",")[-1].strip('"')


def tasks():
    sch = jdlib.load_json(jdlib.CFG_PATH, {}).get("schedule") or {}
    push_at = sch.get("push", "10:00")
    nudge_at = sch.get("nudge", ["10:40", "16:00"])
    user = "%s\\%s" % (os.environ.get("USERDOMAIN", "."), os.environ.get("USERNAME", ""))
    logon = "<LogonTrigger><Delay>PT30S</Delay><UserId>%s</UserId></LogonTrigger>" % escape(user)
    popup = os.path.join(HERE, "apply_popup.py")
    # (名字, 说明, 触发器, 程序, 参数, 时限)；面板常驻不能有时限（PT0S）
    return [
        ("JobDigest-Push", "今日投递 · 每日简报", daily(push_at), PY,
         '"%s"' % os.path.join(HERE, "push.py"), "PT20M"),
        (PANEL_TASK, "今日投递 · 面板（登录后常驻状态栏）", logon, PYW, '"%s"' % popup, "PT0S"),
        ("JobDigest-Nudge", "今日投递 · 面板提醒", "".join(daily(t) for t in nudge_at), PYW,
         '"%s" --nudge' % popup, "PT0S"),
    ]


def schtasks(*args):
    r = subprocess.run(["schtasks"] + list(args), capture_output=True, creationflags=NO_WINDOW)
    return r.returncode, (r.stdout + r.stderr).decode("mbcs", "replace").strip()


def create(task):
    """注册一个任务（已存在就覆盖）→ (返回码, schtasks 的输出)"""
    name, desc, trig, cmd, args, limit = task
    xml = TEMPLATE % dict(user=escape(os.environ.get("USERNAME", "")), desc=escape(desc), sid=current_sid(), trigger=trig,
                          cmd=escape(cmd), args=escape(args), cwd=escape(jdlib.ROOT), limit=limit)
    p = os.path.join(os.environ.get("TEMP", jdlib.ROOT), name + ".xml")
    with io.open(p, "w", encoding="utf-16") as f:          # schtasks 要 UTF-16（带 BOM）
        f.write(xml)
    return schtasks("/Create", "/TN", name, "/XML", p, "/F")


# ───────────────────────── 开机自启动 ─────────────────────────

def _query(name):
    """→ "on" / "off"（停用了）/ "missing"（没注册）"""
    code, xml = schtasks("/Query", "/TN", name, "/XML")
    if code:
        return "missing"
    m = re.search(r"<Settings>.*?</Settings>", xml, re.S)       # 触发器里也有 <Enabled>，只看 Settings 里那个
    return "off" if m and re.search(r"<Enabled>\s*false\s*</Enabled>", m.group(0), re.I) else "on"


def autostart_state():
    """True = 开机自动打开；False = 不会；None = 这个系统没有这功能（面板只有 Windows 版）。"""
    return _query(PANEL_TASK) == "on" if os.name == "nt" else None


def set_autostart(on):
    """开 / 关开机自启动。只影响下次开机，正在跑的面板不动。改不成就报错。"""
    if os.name != "nt":
        raise RuntimeError("开机自启动只支持 Windows")
    now, out = _query(PANEL_TASK), ""
    if on and now == "missing":
        if not os.path.exists(PYW):
            raise RuntimeError("找不到 %s，没法设开机自启动" % PYW)
        out = create(next(t for t in tasks() if t[0] == PANEL_TASK))[1]
    elif on and now == "off":
        out = schtasks("/Change", "/TN", PANEL_TASK, "/ENABLE")[1]
    elif not on and now == "on":
        out = schtasks("/Change", "/TN", PANEL_TASK, "/DISABLE")[1]
    if autostart_state() != bool(on):
        raise RuntimeError("开机自启动没改成：%s" % (out or "Windows 没说原因"))
    return bool(on)


def main():
    names = [t[0] for t in tasks()]
    if "--autostart" in sys.argv:
        want = (sys.argv + [""])[sys.argv.index("--autostart") + 1]
        if want not in ("on", "off"):
            print("开机自动打开状态栏：%s（要改就加 on 或 off）" % ("开" if autostart_state() else "关"))
            return 0
        set_autostart(want == "on")
        print("开机自动打开状态栏：已%s" % ("打开" if want == "on" else "关掉"))
        return 0
    if "--show" in sys.argv:
        for n in names:
            print(schtasks("/Query", "/TN", n, "/FO", "LIST")[1], "\n")
        return 0
    if "--run" in sys.argv:
        print(schtasks("/Run", "/TN", "JobDigest-Push")[1])
        return 0
    if "--remove" in sys.argv:
        for n in names:
            print(n, schtasks("/Delete", "/TN", n, "/F")[1])
        return 0

    if not os.path.exists(PYW):
        print("找不到 %s —— 请用 python.exe（不是 py 启动器或虚拟环境的 shim）运行本脚本" % PYW)
        return 2
    bad = 0
    keep_off = _query(PANEL_TASK) == "off"                     # 之前关掉了开机自启动：重新注册完还是关着
    for t in tasks():
        code, out = create(t)
        print(t[0], out)
        bad += code != 0
    if keep_off:
        set_autostart(False)
        print("开机自动打开状态栏：你之前关掉了，保持关着（要打开：--autostart on）")
    return 2 if bad else 0


if __name__ == "__main__":
    sys.exit(main() or 0)
