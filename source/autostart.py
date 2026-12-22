# -*- coding: utf-8 -*-
"""开机自启：注册“登录时以最高权限运行”的计划任务。

使用任务计划而不是注册表 Run 键，是因为本程序需要管理员权限，
计划任务可以静默地以最高权限启动，不会在每次登录时弹出 UAC。

考虑到中文用户名 / 中文临时目录可能让任务计划程序解析失败，这里：
* 账户一律优先用 SID 表示（Task Scheduler 的 UserId 同时接受 SID 与用户名）；
* XML 临时文件写到纯 ASCII 路径（%SystemRoot%\\Temp）；
* 依次尝试多种注册方式，任一成功即返回。
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile
from xml.sax.saxutils import escape

log = logging.getLogger(__name__)

TASK_NAME = "G15 Performance Center"
SHORTCUT_NAME = "G15 性能中心.lnk"

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# 任务计划程序 COM 常量
_TASK_TRIGGER_LOGON = 9
_TASK_ACTION_EXEC = 0
_TASK_CREATE_OR_UPDATE = 6
_TASK_LOGON_INTERACTIVE_TOKEN = 3
_TASK_RUNLEVEL_HIGHEST = 1
_TASK_INSTANCES_IGNORE_NEW = 2

_TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>{trigger_user}
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{uid}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>true</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{command}</Command>
      <Arguments>{arguments}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def _decode(raw: bytes) -> str:
    if not raw:
        return ""
    for enc in ("gbk", "utf-8", "mbcs"):
        try:
            return raw.decode(enc, errors="replace").strip()
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace").strip()


def _current_user() -> str:
    domain = os.environ.get("USERDOMAIN", "").strip()
    user = os.environ.get("USERNAME", "").strip()
    return f"{domain}\\{user}" if domain else user


def _current_sid() -> str:
    """当前进程令牌里的用户 SID，失败返回空串。"""
    try:
        import win32api
        import win32con
        import win32security

        token = win32security.OpenProcessToken(
            win32api.GetCurrentProcess(), win32con.TOKEN_QUERY
        )
        sid, _attrs = win32security.GetTokenInformation(token, win32security.TokenUser)
        return str(win32security.ConvertSidToStringSid(sid))
    except Exception:
        return ""


def _launch_command() -> tuple[str, str, str]:
    """返回 (可执行文件, 参数, 工作目录)。打包后直接运行 exe；源码运行时用 pythonw。"""
    if getattr(sys, "frozen", False):
        return sys.executable, "--minimized", os.path.dirname(sys.executable)
    python = sys.executable
    pythonw = os.path.join(os.path.dirname(python), "pythonw.exe")
    if os.path.exists(pythonw):
        python = pythonw
    script = os.path.abspath(sys.argv[0])
    return python, f'"{script}" --minimized', os.path.dirname(script)


def _connect():
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    service = win32com.client.Dispatch("Schedule.Service")
    service.Connect()
    return service


# ────────────────────────── 查询 ──────────────────────────
def _shortcut_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(
        base, "Microsoft", "Windows", "Start Menu", "Programs", "Startup", SHORTCUT_NAME
    )


def _shortcut_exists() -> bool:
    try:
        return os.path.isfile(_shortcut_path())
    except Exception:
        return False


def is_enabled() -> bool:
    try:
        root = _connect().GetFolder("\\")
        root.GetTask(TASK_NAME)
        return True
    except Exception:
        pass
    try:
        proc = subprocess.run(
            ["schtasks", "/query", "/tn", TASK_NAME],
            capture_output=True,
            timeout=15,
            creationflags=_CREATE_NO_WINDOW,
        )
        if proc.returncode == 0:
            return True
    except Exception:
        pass
    return _shortcut_exists()


# ────────────────────────── 注册：schtasks + XML ──────────────────────────
def _write_task_xml(uid: str, scoped_trigger: bool = True) -> str:
    command, arguments, _workdir = _launch_command()
    trigger_user = f"\n      <UserId>{escape(uid)}</UserId>" if scoped_trigger else ""
    xml = _TASK_XML.format(
        uid=escape(uid),
        trigger_user=trigger_user,
        command=escape(command),
        arguments=escape(arguments),
    )
    dirs = []
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    dirs.append(os.path.join(system_root, "Temp"))
    program_data = os.environ.get("ProgramData", r"C:\ProgramData")
    dirs.append(os.path.join(program_data, "G15PerformanceCenter"))
    dirs.append(tempfile.gettempdir())
    last_exc: Exception | None = None
    for d in dirs:
        try:
            os.makedirs(d, exist_ok=True)
            fd, path = tempfile.mkstemp(suffix=".xml", prefix="g15_task_", dir=d)
            with os.fdopen(fd, "w", encoding="utf-16") as f:
                f.write(xml)
            return path
        except Exception as exc:
            last_exc = exc
            continue
    raise OSError(f"无法写入任务 XML 临时文件: {last_exc}")


def _enable_with_schtasks(uid: str, scoped_trigger: bool = True) -> tuple[bool, str]:
    tmp_path = ""
    try:
        tmp_path = _write_task_xml(uid, scoped_trigger=scoped_trigger)
        proc = subprocess.run(
            ["schtasks", "/create", "/tn", TASK_NAME, "/xml", tmp_path, "/f"],
            capture_output=True,
            timeout=20,
            creationflags=_CREATE_NO_WINDOW,
        )
        out = _decode((proc.stdout or b"") + (proc.stderr or b""))
        if proc.returncode == 0:
            log.info("已通过 schtasks 创建开机自启任务 (uid=%s, scoped=%s)", uid, scoped_trigger)
            return True, ""
        return False, out or f"schtasks 返回码 {proc.returncode}"
    except Exception as exc:
        return False, repr(exc)
    finally:
        if tmp_path:
            try:
                os.remove(tmp_path)
            except OSError:
                pass


# ────────────────────────── 注册：COM ──────────────────────────
def _enable_with_com(
    uid: str, empty_credentials: bool, scoped_trigger: bool = True
) -> tuple[bool, str]:
    try:
        service = _connect()
        root = service.GetFolder("\\")
        command, arguments, workdir = _launch_command()

        td = service.NewTask(0)
        td.RegistrationInfo.Description = "G15 Performance Center"

        principal = td.Principal
        principal.UserId = uid
        principal.LogonType = _TASK_LOGON_INTERACTIVE_TOKEN
        principal.RunLevel = _TASK_RUNLEVEL_HIGHEST

        settings = td.Settings
        settings.DisallowStartIfOnBatteries = False
        settings.StopIfGoingOnBatteries = False
        settings.StartWhenAvailable = True
        settings.Enabled = True
        settings.Hidden = False
        settings.ExecutionTimeLimit = "PT0S"
        settings.Priority = 7
        settings.MultipleInstances = _TASK_INSTANCES_IGNORE_NEW

        trigger = td.Triggers.Create(_TASK_TRIGGER_LOGON)
        if scoped_trigger:
            trigger.UserId = uid
        trigger.Enabled = True

        action = td.Actions.Create(_TASK_ACTION_EXEC)
        action.Path = command
        action.Arguments = arguments
        action.WorkingDirectory = workdir

        if empty_credentials:
            user_arg, pwd_arg = "", ""
        else:
            user_arg, pwd_arg = None, None
        root.RegisterTaskDefinition(
            TASK_NAME,
            td,
            _TASK_CREATE_OR_UPDATE,
            user_arg,
            pwd_arg,
            _TASK_LOGON_INTERACTIVE_TOKEN,
        )
        log.info("已通过 COM 创建开机自启任务 (uid=%s, empty_creds=%s, scoped=%s)", uid, empty_credentials, scoped_trigger)
        return True, ""
    except Exception as exc:
        return False, repr(exc)


# ────────────────────────── 兼容方案：启动文件夹快捷方式 ──────────────────────────
def _enable_with_startup_shortcut() -> tuple[bool, str]:
    """任务计划被系统策略/安全软件拦截时的兼容方案：写入启动文件夹快捷方式。

    由于程序清单要求管理员权限，登录 Windows 时会弹出一次 UAC 确认，点“是”后
    程序即以管理员身份驻留托盘（参数 --minimized，不显示主窗口）。
    """
    try:
        command, arguments, workdir = _launch_command()
        path = _shortcut_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        shell = win32com.client.Dispatch("WScript.Shell")
        lnk = shell.CreateShortcut(path)
        lnk.TargetPath = command
        lnk.Arguments = arguments
        lnk.WorkingDirectory = workdir
        lnk.Description = "G15 性能中心 — 登录后驻留托盘，让 G 键可用"
        lnk.WindowStyle = 1
        lnk.Save()
        log.info("已通过启动文件夹快捷方式设置开机自启: %s", path)
        return True, ""
    except Exception as exc:
        return False, repr(exc)


def _disable_startup_shortcut() -> tuple[bool, str]:
    try:
        path = _shortcut_path()
        if os.path.isfile(path):
            os.remove(path)
        return True, ""
    except Exception as exc:
        return False, repr(exc)


# ────────────────────────── 对外接口 ──────────────────────────
def enable() -> tuple[bool, str]:
    """启用开机自启。

    返回 (是否成功, 模式说明)：模式 "" 表示计划任务（静默启动）；
    "shortcut" 表示兼容方式（启动文件夹快捷方式，登录时需点一次 UAC 确认）。
    """
    user = _current_user()
    sid = _current_sid()
    errors: list[str] = []
    uid = sid or user
    # 1) 计划任务：schtasks 导入 XML（账户标识优先用 SID）
    ok, msg = _enable_with_schtasks(uid, scoped_trigger=True)
    if ok:
        return True, ""
    log.warning("开机自启(schtasks, uid=%s) 失败: %s", uid, msg)
    errors.append(f"schtasks: {msg}")
    # 2) 计划任务：COM 接口
    ok, msg = _enable_with_com(uid, empty_credentials=True, scoped_trigger=True)
    if ok:
        return True, ""
    log.warning("开机自启(COM, uid=%s) 失败: %s", uid, msg)
    errors.append(f"COM: {msg}")
    # 3) 兼容方案：启动文件夹快捷方式（登录时需点一次 UAC 确认）
    log.warning("计划任务方式均失败，改用启动文件夹兼容方案: %s", errors[0])
    ok, msg = _enable_with_startup_shortcut()
    if ok:
        return True, "shortcut"
    errors.append(f"shortcut: {msg}")
    log.error("创建开机自启失败: %s", " | ".join(errors))
    return False, errors[0] if errors else "未知错误"


# ────────────────────────── 删除 ──────────────────────────
def _disable_with_schtasks() -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            ["schtasks", "/delete", "/tn", TASK_NAME, "/f"],
            capture_output=True,
            timeout=20,
            creationflags=_CREATE_NO_WINDOW,
        )
        out = _decode((proc.stdout or b"") + (proc.stderr or b""))
        if proc.returncode == 0:
            return True, ""
        if "找不到" in out or "cannot find" in out.lower() or "不存在" in out:
            return True, ""
        return False, out or f"schtasks 返回码 {proc.returncode}"
    except Exception as exc:
        return False, repr(exc)


def _disable_with_com() -> tuple[bool, str]:
    try:
        root = _connect().GetFolder("\\")
        existed = True
        try:
            root.GetTask(TASK_NAME)
        except Exception:
            existed = False
        if existed:
            root.DeleteTask(TASK_NAME, 0)
            try:
                root.GetTask(TASK_NAME)
                return False, "删除后任务仍然存在"
            except Exception:
                pass
        return True, ""
    except Exception as exc:
        return False, repr(exc)


def disable() -> tuple[bool, str]:
    errors: list[str] = []
    task_removed = False
    for label, func in (("schtasks", _disable_with_schtasks), ("COM", _disable_with_com)):
        ok, msg = func()
        if ok:
            task_removed = True
            log.info("已删除开机自启任务（%s）", label)
            break
        log.warning("删除开机自启任务 %s 失败: %s", label, msg)
        errors.append(msg)
    sc_ok, sc_msg = _disable_startup_shortcut()
    if not sc_ok:
        errors.append(f"shortcut: {sc_msg}")
    if task_removed or sc_ok:
        return True, ""
    return False, errors[0] if errors else "未知错误"
