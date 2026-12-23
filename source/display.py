# -*- coding: utf-8 -*-
"""显示输出控制：独显直连（dGPU Only）/ 混合输出（Hybrid）。

实现依据（只读探测 + 公开逆向资料整理）：

* 戴尔 BIOS 属性（MUX 硬开关）
    - ``root\\dcim\\sysman\\biosattributes`` → ``EnumerationAttribute``
    - 属性名 ``HybridGraphics``：Enabled = 允许混合输出 / Advanced Optimus，
      Disabled = 固件锁定独显直连（开机时核显被禁用，内屏由独显直接驱动）
    - 写入：``BIOSAttributeInterface.SetAttribute``（修改后需重启生效）
* NVIDIA 动态显示切换（DDS / Advanced Optimus，热切换、无需重启）
    - ``nvcpl.dll`` 导出 ``NvCplApiInit / GetInfo / SetSetting / Execute / Close``
    - 读取：``NvCplApiGetInfo(0x17)``，16 字节结构：
      [0] IsSupported [1] IsAutomatic [4..7] MuxState(1=Optimus 2=dGPU)
      [8..11] KmdResponse [12..15] SrType
    - 写入：``NvCplApiSetSetting(1, &status, 0x332, buf16, 16)``
      再 ``NvCplApiExecute(0x10000, 0, -1)`` 提交
    - DDS 仅在 BIOS 的 HybridGraphics = Enabled 时才可用

所有失败都以 (ok, message) 或 state 字典返回，不向界面抛异常。
"""
from __future__ import annotations

import base64
import ctypes
import locale
import logging
import os
import re
import struct
import subprocess
import threading
import time

log = logging.getLogger(__name__)

BIOS_NS = r"root\dcim\sysman\biosattributes"
ATTR_HYBRID = "HybridGraphics"

# 状态标签：界面只会显示这三种结果之一
STATUS_DGPU = "已直连"
STATUS_HYBRID = "混合"
STATUS_UNKNOWN = "读不到"
STATUS_LABELS = (STATUS_DGPU, STATUS_HYBRID, STATUS_UNKNOWN)

# 机型档案：不同机型按具体型号选用对应的识别方式（BIOS 属性名 / 是否支持 NVIDIA DDS 热切换）。
# 未列出的机型使用通用档案（仍按 HybridGraphics 属性 + 核显状态识别，读不到则返回「读不到」）。
MODEL_PROFILES = (
    (
        re.compile(r"G15\s*55(?:0[05]|1[015]|2[015]|30)", re.I),
        {"name": "Dell G15 系列", "bios_attr": "HybridGraphics", "dds": True},
    ),
    (
        re.compile(r"G16\s*76(?:1[05]|2[05]|30)", re.I),
        {"name": "Dell G16 系列", "bios_attr": "HybridGraphics", "dds": True},
    ),
    (
        re.compile(r"Alienware\s*(?:m1[5-8]|x1[4-7])", re.I),
        {"name": "Alienware 系列", "bios_attr": "HybridGraphics", "dds": True},
    ),
)
DEFAULT_PROFILE = {"name": "通用戴尔机型", "bios_attr": "HybridGraphics", "dds": None}

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# NvCplApi 常量
_INFO_DDS_STATE = 0x17
_SETTING_DDS_STATE = 0x332
_SETTING_BLOCKING_APPS = 0x333
_CMD_COMMIT = 0x10000

_DDS_ERRORS = {
    1: "NVIDIA API 调用失败",
    3: "NVIDIA API 未初始化",
    7: "当前驱动未实现该接口",
    8: "参数无效",
    9: "访问被拒绝",
}

_BIOS_STATUS = {
    0: "成功",
    1: "失败",
    2: "参数无效",
    3: "拒绝访问",
    4: "不支持",
    5: "内存错误",
    6: "协议错误",
}


def _decode(data: bytes) -> str:
    for enc in (locale.getpreferredencoding(False), "utf-8", "mbcs"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", "ignore")


def _run_ps(script: str, timeout: float = 30.0) -> tuple[int, str]:
    """在隐藏窗口中执行 PowerShell 脚本，返回 (returncode, 输出文本)。"""
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    proc = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-EncodedCommand",
            enc,
        ],
        capture_output=True,
        timeout=timeout,
        creationflags=_CREATE_NO_WINDOW,
    )
    out = _decode(proc.stdout or b"") + _decode(proc.stderr or b"")
    return proc.returncode, out


# ────────────────────────── NVIDIA DDS ──────────────────────────
def _find_nvcpl() -> str | None:
    prog = os.environ.get("ProgramFiles", r"C:\Program Files")
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    candidates = (
        os.path.join(prog, "NVIDIA Corporation", "NVIDIA App", "NvCpl", "nvcpl.dll"),
        os.path.join(prog, "NVIDIA Corporation", "Control Panel Client", "nvcpl.dll"),
        os.path.join(system_root, "System32", "nvcpl.dll"),
    )
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


class _DdsSession:
    """nvcpl.dll NvCplApi 会话（每次读取/切换独立打开、用完关闭）。"""

    def __init__(self) -> None:
        self._lib: int = 0
        self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k32.LoadLibraryW.restype = ctypes.c_void_p
        self._k32.LoadLibraryW.argtypes = [ctypes.c_wchar_p]
        self._k32.GetProcAddress.restype = ctypes.c_void_p
        self._k32.GetProcAddress.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        self._k32.FreeLibrary.restype = ctypes.c_int
        self._k32.FreeLibrary.argtypes = [ctypes.c_void_p]
        self._init = None
        self._close = None
        self._get_info = None
        self._get_setting = None
        self._set_setting = None
        self._execute = None
        self._opened = False

    def open(self) -> tuple[bool, str]:
        path = _find_nvcpl()
        if not path:
            return False, "未找到 NVIDIA 控制面板组件（nvcpl.dll）"
        self._lib = int(self._k32.LoadLibraryW(path) or 0)
        if not self._lib:
            return False, f"加载 {os.path.basename(path)} 失败（{ctypes.get_last_error()}）"

        def proc(name: str, proto):
            addr = self._k32.GetProcAddress(self._lib, name.encode("ascii"))
            return ctypes.CFUNCTYPE(*proto)(addr) if addr else None

        int_t = ctypes.c_int
        u32 = ctypes.c_uint32
        u64 = ctypes.c_uint64
        self._init = proc("NvCplApiInit", (int_t,))
        self._close = proc("NvCplApiClose", (int_t,))
        self._get_info = proc(
            "NvCplApiGetInfo", (int_t, u32, u32, ctypes.c_void_p, ctypes.POINTER(u64))
        )
        self._get_setting = proc(
            "NvCplApiGetSetting", (int_t, u32, ctypes.POINTER(u32), u32, ctypes.c_void_p, u64)
        )
        self._set_setting = proc(
            "NvCplApiSetSetting", (int_t, u32, ctypes.POINTER(u32), u32, ctypes.c_void_p, u64)
        )
        self._execute = proc("NvCplApiExecute", (int_t, u32, u32, ctypes.c_int))
        if not all(
            (self._init, self._close, self._get_info, self._set_setting, self._execute)
        ):
            self.close()
            return False, "nvcpl.dll 缺少所需的 NvCplApi 导出函数"
        ret = int(self._init())
        if ret != 0:
            self.close()
            return False, f"NvCplApiInit 失败（{ret}）"
        self._opened = True
        return True, ""

    def close(self) -> None:
        try:
            if self._opened and self._close is not None:
                self._close()
        except Exception:
            log.exception("NvCplApiClose 异常")
        self._opened = False
        self._init = self._close = None
        self._get_info = self._set_setting = self._execute = None
        self._get_setting = None
        if self._lib:
            try:
                self._k32.FreeLibrary(self._lib)
            except Exception:
                pass
            self._lib = 0

    def get_info(self, info_type: int) -> tuple[int, bytes]:
        if self._get_info is None:
            return -1, b""
        buf = ctypes.create_string_buffer(16)
        size = ctypes.c_uint64(16)
        ret = int(
            self._get_info(
                int(info_type), 0, ctypes.cast(buf, ctypes.c_void_p), ctypes.byref(size)
            )
        )
        return ret, bytes(buf.raw)

    def has_blocking_apps(self) -> bool:
        if self._get_setting is None:
            return False
        buf = ctypes.create_string_buffer(4)
        status = ctypes.c_uint32(0)
        try:
            ret = int(
                self._get_setting(
                    1,
                    ctypes.byref(status),
                    _SETTING_BLOCKING_APPS,
                    ctypes.cast(buf, ctypes.c_void_p),
                    1,
                )
            )
            return ret == 0 and status.value == 0 and buf.raw[0] != 0
        except Exception:
            return False

    def set_dds_raw(self, automatic: bool, mux: int) -> tuple[bool, str]:
        if self._set_setting is None or self._execute is None:
            return False, "nvcpl.dll 接口不完整"
        buf = ctypes.create_string_buffer(16)
        buf[0] = 1  # version / enabled
        buf[1] = 1 if automatic else 0  # IsAutomatic
        struct.pack_into("<I", buf, 4, int(mux))  # 目标 MUX 状态
        status = ctypes.c_uint32(0)
        ret = int(
            self._set_setting(
                1,
                ctypes.byref(status),
                _SETTING_DDS_STATE,
                ctypes.cast(buf, ctypes.c_void_p),
                16,
            )
        )
        if ret != 0 or status.value != 0:
            return False, f"写入显示模式失败（接口 {ret}，状态 {status.value}）"
        ret = int(self._execute(_CMD_COMMIT, 0, -1))
        if ret != 0:
            return False, f"提交显示模式切换失败（接口 {ret}）"
        return True, ""


def read_dds() -> tuple[dict | None, str]:
    sess = _DdsSession()
    ok, msg = sess.open()
    if not ok:
        return None, msg
    try:
        ret, raw = sess.get_info(_INFO_DDS_STATE)
        if ret != 0:
            return None, _DDS_ERRORS.get(ret, f"DDS 状态读取失败（{ret}）")
        if len(raw) < 16:
            return None, "DDS 状态数据长度异常"
        supported = raw[0] != 0
        automatic = raw[1] != 0
        mux, kmd, sr_type = struct.unpack_from("<III", raw, 4)
        return {
            "supported": supported,
            "auto": automatic,
            "mux": int(mux),
            "kmd": int(kmd),
            "sr": int(sr_type),
        }, ""
    finally:
        sess.close()


def set_dds(target: str) -> tuple[bool, str]:
    """target: ``"dgpu"``（仅限 NVIDIA GPU）或 ``"hybrid"``（自动选择）。"""
    if target not in ("dgpu", "hybrid"):
        return False, "未知的显示模式"
    sess = _DdsSession()
    ok, msg = sess.open()
    if not ok:
        return False, msg
    try:
        ret, raw = sess.get_info(_INFO_DDS_STATE)
        if ret != 0:
            return False, _DDS_ERRORS.get(ret, f"DDS 状态读取失败（{ret}）")
        if not raw or raw[0] == 0:
            return False, "当前固件未启用动态显示切换（需先在 BIOS 开启混合输出并重启）"
        if sess.has_blocking_apps():
            log.warning("DDS 检测到可能阻塞切换的 3D 程序，仍按用户确认继续")
        auto = target == "hybrid"
        mux = 2 if target == "dgpu" else 1
        ok, msg = sess.set_dds_raw(auto, mux)
        if not ok:
            return False, msg
        # 等待驱动确认（切换时屏幕会黑屏 1~2 秒，实际耗时约 1~6 秒）
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            time.sleep(0.45)
            r2, raw2 = sess.get_info(_INFO_DDS_STATE)
            if r2 != 0 or len(raw2) < 16:
                continue
            supp2, auto2 = raw2[0] != 0, raw2[1] != 0
            mux2, kmd2, _ = struct.unpack_from("<III", raw2, 4)
            if not supp2 or kmd2 != 0:
                continue
            if target == "dgpu" and mux2 == 2 and not auto2:
                return True, ""
            if target == "hybrid" and auto2:
                return True, ""
        return False, "驱动未在预期时间内确认切换（请检查屏幕是否已变化）"
    finally:
        sess.close()


# ────────────────────────── 机型识别 ──────────────────────────
def profile_for_model(model: str) -> dict:
    """根据机型字符串（如 ``Dell Inc. G15 5520``）返回识别档案。"""
    text = str(model or "").strip()
    for pattern, profile in MODEL_PROFILES:
        if pattern.search(text):
            return dict(profile)
    return dict(DEFAULT_PROFILE)


# ────────────────────────── 戴尔 BIOS 属性 ──────────────────────────
def read_bios_hybrid(attr: str = ATTR_HYBRID) -> tuple[str | None, str]:
    """读取 BIOS 属性（默认 HybridGraphics）当前值，返回 ("Enabled"|"Disabled"|None, 错误信息)。"""
    attr = str(attr or ATTR_HYBRID).replace("'", "")
    try:
        import pythoncom
        import win32com.client

        try:
            pythoncom.CoInitialize()
        except Exception:
            pass
        locator = win32com.client.Dispatch("WbemScripting.SWbemLocator")
        service = locator.ConnectServer(".", BIOS_NS)
        result = service.ExecQuery(
            f"SELECT * FROM EnumerationAttribute WHERE AttributeName='{attr}'"
        )
        for item in result:
            value = str(item.CurrentValue or "").strip()
            if value:
                return value, ""
        return None, f"未找到 {attr} 属性"
    except Exception as exc:
        return None, str(exc)


def _parse_status_line(text: str) -> tuple[int | None, str]:
    m = re.search(r"STATUS=(-?\d+)", text)
    status = int(m.group(1)) if m else None
    m2 = re.search(r"ERROR=(.+)", text)
    error = m2.group(1).strip() if m2 else ""
    return status, error


def set_bios_hybrid(enabled: bool, attr: str = ATTR_HYBRID) -> tuple[bool, str]:
    """通过 BIOSAttributeInterface.SetAttribute 修改 HybridGraphics（需重启生效）。"""
    value = "Enabled" if enabled else "Disabled"
    attr = str(attr or ATTR_HYBRID).replace("'", "")
    script = (
        "$ErrorActionPreference='Stop';"
        "try{"
        "$iface=@(Get-CimInstance -Namespace 'root\\dcim\\sysman\\biosattributes' "
        "-ClassName 'BIOSAttributeInterface' -ErrorAction Stop)[0];"
        "if($null -eq $iface){Write-Output 'ERROR=BIOSAttributeInterface not found';exit 0};"
        f"$r=Invoke-CimMethod -InputObject $iface -MethodName SetAttribute -Arguments "
        f"@{{AttributeName='{attr}';AttributeValue='{value}';"
        "SecType=[uint32]0;SecHndCount=[uint32]0;SecHandle=[byte[]]@()};"
        "Write-Output ('STATUS='+$r.Status)"
        "}catch{Write-Output ('ERROR='+$_.Exception.Message)}"
    )
    try:
        code, out = _run_ps(script, timeout=45.0)
    except Exception as exc:
        return False, f"调用 BIOS 接口异常：{exc}"
    status, error = _parse_status_line(out)
    if status is None:
        detail = error or out.strip()[:90] or f"PowerShell 返回码 {code}"
        return False, f"BIOS 写入失败：{detail}"
    if status != 0:
        return False, _BIOS_STATUS.get(status, f"BIOS 返回状态 {status}")
    # 回读确认
    value_now, err = read_bios_hybrid(attr)
    if value_now is not None and value_now.lower() != value.lower():
        return False, f"BIOS 未接受新值（仍为 {value_now}）"
    log.info("BIOS %s 已设置为 %s", attr, value)
    return True, ""


# ────────────────────────── 状态综合 ──────────────────────────
class DisplayManager:
    """读取本机显示输出状态并执行切换。所有方法供后台线程调用。"""

    def __init__(self) -> None:
        self._cim = None
        self._model: str | None = None
        self._lock = threading.Lock()

    def _connect(self):
        import pythoncom
        import wmi

        try:
            pythoncom.CoInitialize()
        except Exception:
            pass
        if self._cim is None:
            self._cim = wmi.WMI(find_classes=False)
        return self._cim

    def _igpu_active(self) -> bool | None:
        """Windows 中 Intel 核显是否处于正常工作状态。"""
        try:
            controllers = self._connect().Win32_VideoController()
        except Exception:
            self._cim = None
            return None
        found = False
        for vc in controllers:
            name = str(getattr(vc, "Name", "") or "")
            if "Intel" in name or "Iris" in name or "UHD" in name:
                found = True
                status = str(getattr(vc, "Status", "") or "")
                if status.lower() == "ok":
                    return True
        return False if found else None

    def _read_model(self) -> str:
        """读取本机型号（例如 ``Dell Inc. G15 5520``），用于按机型选择识别方式。"""
        if self._model is not None:
            return self._model
        model = ""
        try:
            for cs in self._connect().Win32_ComputerSystem():
                vendor = str(getattr(cs, "Manufacturer", "") or "").strip()
                name = str(getattr(cs, "Model", "") or "").strip()
                model = f"{vendor} {name}".strip()
                break
        except Exception:
            self._cim = None
            model = ""
        self._model = model
        return model

    def read_state(self) -> dict:
        """只读方式读取显示输出状态；不会修改任何 BIOS 或驱动设置。"""
        with self._lock:
            model = self._read_model()
            profile = profile_for_model(model)
            attr = str(profile.get("bios_attr") or ATTR_HYBRID)
            dds_allowed = profile.get("dds")

            bios, bios_err = read_bios_hybrid(attr)
            if dds_allowed is False:
                dds, dds_err = None, "当前机型档案不支持 NVIDIA 动态显示切换"
            else:
                dds, dds_err = read_dds()
            igpu = self._igpu_active()

            supported = bool(dds and dds.get("supported")) and dds_allowed is not False
            effective = "unknown"
            source = "none"
            hot = False
            pending = None

            if bios == "Disabled":
                if igpu is True:
                    # BIOS 已保存为独显直连，但尚未重启：目前仍是混合输出
                    effective, source, hot, pending = "hybrid", "bios", False, "dgpu"
                else:
                    effective, source, hot = "dgpu", "bios", False
            elif bios == "Enabled":
                if supported and dds is not None and (
                    dds.get("auto") or dds.get("mux") in (1, 2)
                ):
                    mux = int(dds.get("mux", 0))
                    auto = bool(dds.get("auto"))
                    if auto:
                        effective, source, hot = "hybrid", "dds", True
                    elif mux == 2:
                        effective, source, hot = "dgpu", "dds", True
                    else:
                        effective, source, hot = "hybrid", "dds", True
                elif igpu is True:
                    effective, source, hot = "hybrid", "bios", False
                elif igpu is False:
                    # BIOS 已保存为混合输出，但尚未重启：目前仍是独显输出
                    effective, source, hot, pending = "dgpu", "bios", False, "hybrid"
                else:
                    effective, source, hot = "unknown", "bios", False
            else:
                # 读不到 BIOS 属性（例如非管理员）：按核显状态推断，仅用于只读展示
                if igpu is True:
                    effective, source, hot = "hybrid", "os", False
                elif igpu is False:
                    effective, source, hot = "dgpu", "os", False
                else:
                    effective, source, hot = "unknown", "os", False

            return {
                "model": model,
                "profile": profile.get("name", ""),
                "attr": attr,
                "bios": bios,
                "bios_error": bios_err,
                "dds": dds,
                "dds_error": dds_err,
                "igpu": igpu,
                "effective": effective,
                "source": source,
                "hot": hot,
                "pending": pending,
                "stamp": time.time(),
            }

    # ---- 切换 ----
    def set_bios_hybrid(self, enabled: bool, attr: str | None = None) -> tuple[bool, str]:
        with self._lock:
            if attr is None:
                profile = profile_for_model(self._read_model())
                attr = str(profile.get("bios_attr") or ATTR_HYBRID)
            return set_bios_hybrid(enabled, attr)

    def set_dds(self, target: str) -> tuple[bool, str]:
        with self._lock:
            return set_dds(target)


def describe_state(state: dict) -> tuple[str, str]:
    """把状态字典转换成 (只读状态标签, 说明文案)。

    标签只会是 STATUS_LABELS 之一：``已直连`` / ``混合`` / ``读不到``；
    绝不返回“未开启 / 未知 / 未连接”等其他字样。
    """
    if not state:
        return STATUS_UNKNOWN, "正在读取显卡直连状态…"
    eff = state.get("effective")
    pending = state.get("pending")
    source = state.get("source")
    hot = bool(state.get("hot"))
    dds = state.get("dds") or {}

    if eff == "dgpu":
        if pending == "hybrid":
            return STATUS_DGPU, "已改为混合 · 重启电脑后生效"
        if source == "bios":
            return STATUS_DGPU, "BIOS 锁定独显输出 · 内屏由独立显卡直接驱动"
        if source == "dds" and hot:
            return STATUS_DGPU, "仅使用 NVIDIA 显卡输出 · 可免重启切换"
        if source == "os":
            return STATUS_DGPU, "未检测到核显输出 · 内屏由独立显卡直接驱动"
        return STATUS_DGPU, "内屏由独立显卡直接输出"

    if eff == "hybrid":
        if pending == "dgpu":
            return STATUS_HYBRID, "已改为独显直连 · 重启电脑后生效"
        if source == "dds" and hot:
            if dds.get("auto"):
                return STATUS_HYBRID, "自动选择显卡 · 按程序负载在核显与独显间切换"
            return STATUS_HYBRID, "Optimus 模式 · 独显负责渲染，核显负责输出"
        if source == "bios":
            return STATUS_HYBRID, "核显负责输出 · 可切换为独显直连"
        if source == "os":
            return STATUS_HYBRID, "核显与独显协同输出"
        return STATUS_HYBRID, "核显与独显协同输出"

    return STATUS_UNKNOWN, "未能识别当前显卡直连状态（可能需要管理员权限或机型不支持）"


def open_nvidia_settings() -> tuple[bool, str]:
    """C 方案：打开 NVIDIA 控制面板（3D 设置 → 管理显示模式）。"""
    try:
        code, out = _run_ps(
            "(Get-AppxPackage -Name NVIDIACorp.NVIDIAControlPanel | "
            "Select-Object -First 1).PackageFamilyName",
            timeout=12.0,
        )
        pfn = ""
        for line in reversed((out or "").splitlines()):
            line = line.strip()
            if line and " " not in line and "NVIDIACorp" in line:
                pfn = line
                break
        if pfn:
            subprocess.Popen(
                ["explorer.exe", f"shell:AppsFolder\\{pfn}!NVIDIACorp.NVIDIAControlPanel"],
                creationflags=_CREATE_NO_WINDOW,
            )
            return True, ""
    except Exception:
        log.exception("打开 NVIDIA 控制面板失败")
    prog = os.environ.get("ProgramFiles", r"C:\Program Files")
    for cand in (
        os.path.join(prog, "NVIDIA Corporation", "Control Panel Client", "nvcplui.exe"),
        os.path.join(prog, "NVIDIA Corporation", "NVIDIA App", "CEF", "NVIDIA App.exe"),
    ):
        if os.path.isfile(cand):
            try:
                os.startfile(cand)  # noqa: S606
                return True, ""
            except Exception:
                continue
    return False, "未找到 NVIDIA 控制面板或 NVIDIA App"
