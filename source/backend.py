# -*- coding: utf-8 -*-
"""戴尔 G 系列（G15 等）性能模式 / 散热控制后端。

直接调用 BIOS 暴露在 WMI ``root\\WMI`` 命名空间下的
``AWCCWmiMethodFunction`` 类，不依赖 Alienware Command Center。

接口说明（逆向整理自 tcc-g15 项目与 Linux alienware-wmi 文档）：

* ``Thermal_Information(arg)``
    - 读取传感器温度: ``(sensor_id << 8) | 4``
    - 读取风扇转速:   ``(fan_id << 8) | 5``          （RPM）
    - 读取风扇百分比: ``(fan_id << 8) | 6``
* ``GetFanSensors(arg)``
    - 风扇关联的传感器数量: ``(fan_id << 8) | 1``
    - 第 n 个关联传感器 ID: ``(n << 16) | (fan_id << 8) | 2``
* ``Thermal_Control(arg)``
    - 切换散热配置文件: ``(profile << 8) | 1``       （返回 0 表示成功）
    - 设置自定义风扇转速: ``(percent << 16) | (fan_id << 8) | 2``
"""
from __future__ import annotations

import logging
import threading
from enum import Enum

log = logging.getLogger(__name__)

# ── WMI 常量 ────────────────────────────────────────────────────────────
SENSOR_ID_FIRST = 0x01
SENSOR_ID_LAST = 0x30
FAN_ID_FIRST = 0x31
FAN_ID_LAST = 0x63

# 散热配置文件代码（Thermal_Control 第一个字节）
PROFILE_CUSTOM = 0x00
PROFILE_BALANCED = 0x97        # 传统机型
PROFILE_BALANCED_USTT = 0xA0   # USTT 机型（部分新机型只认这个）
PROFILE_GMODE = 0xAB

MAX_FANS = 2


class Mode(str, Enum):
    """软件层面暴露的三种模式。"""

    BALANCED = "balanced"
    GMODE = "gmode"
    CUSTOM = "custom"


class BackendError(RuntimeError):
    """后端初始化失败。"""


class DeviceInfo:
    """本机型号信息（仅用于界面展示）。"""

    def __init__(self, product: str = "", vendor: str = "") -> None:
        self.vendor = vendor or "Dell"
        self.product = product or "G 系列"

    @property
    def label(self) -> str:
        product = self.product.strip()
        vendor = self.vendor.strip()
        if not product:
            return "Dell G 系列"
        brand = vendor.split()[0] if vendor else ""
        # 机型名已经带品牌（如 "Dell G15 5520"）时不重复拼接；
        # 厂商是 "Dell Inc." 这类带后缀的只取品牌词 "Dell"。
        if brand and not product.lower().startswith(brand.lower()):
            return f"{brand} {product}"
        return product


def read_device_info() -> DeviceInfo:
    """从注册表读取机型，读不到时返回占位信息（不抛异常）。"""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS"
        ) as key:
            product = _reg_value(key, "SystemProductName")
            vendor = _reg_value(key, "SystemManufacturer")
            return DeviceInfo(product=product, vendor=vendor)
    except Exception:  # pragma: no cover - 仅在非常规系统上触发
        return DeviceInfo()


def _reg_value(key, name: str) -> str:
    try:
        import winreg

        value, _ = winreg.QueryValueEx(key, name)
        return str(value).strip("\x00 ")
    except OSError:
        return ""


# ── WMI 调用封装 ────────────────────────────────────────────────────────
class AwccWmi:
    """对 AWCCWmiMethodFunction 的薄封装，所有方法统一返回 int 或 None。"""

    def __init__(self) -> None:
        try:
            import pythoncom
            import wmi
        except Exception as exc:  # pragma: no cover
            raise BackendError(f"缺少 WMI 依赖：{exc}") from exc

        pythoncom.CoInitialize()
        try:
            conn = wmi.WMI(namespace="root\\WMI", find_classes=False)
            instances = conn.AWCCWmiMethodFunction()
        except Exception as exc:
            raise BackendError(
                "无法访问 WMI 接口（请确认以管理员身份运行，且本机为戴尔 G 系列 / Alienware 笔记本）"
            ) from exc

        if not instances:
            raise BackendError("系统未提供 AWCCWmiMethodFunction 接口，本机可能不支持")

        self._inst = instances[0]
        self._cache: dict = {}
        for name in ("Thermal_Information", "Thermal_Control", "GetFanSensors"):
            fn = getattr(self._inst, name, None)
            if not callable(fn):
                raise BackendError(f"WMI 接口缺少方法 {name}")
            self._cache[name] = fn

    def call(self, method: str, arg: int):
        fn = self._cache.get(method)
        if fn is None:
            fn = getattr(self._inst, method, None)
            if not callable(fn):
                return None
            self._cache[method] = fn
        try:
            res = fn(int(arg) & 0xFFFFFFFF)
        except Exception:
            log.exception("WMI 调用 %s(0x%08X) 失败", method, arg)
            return None
        if isinstance(res, (tuple, list)):
            value = res[0] if res else None
        else:
            value = res
        if not isinstance(value, int) or value < 0 or value in (-1, 0xFFFFFFFF):
            return None
        return value


# ── 业务层 ──────────────────────────────────────────────────────────────
class ThermalBackend:
    """风扇扫描、遥测读取、模式切换与自定义调速。"""

    ROLE_CPU = "cpu"
    ROLE_GPU = "gpu"

    def __init__(self) -> None:
        self.wmi = AwccWmi()
        self.fans: list[tuple[int, list[int]]] = []
        self.mode = Mode.BALANCED
        self._balanced_profile = None
        self._lock = threading.Lock()
        self._scan_fans()
        if not self.fans:
            raise BackendError("未检测到可控风扇，本机可能不支持该 WMI 散热接口")

    # -------- 硬件探测 --------
    def _scan_fans(self) -> None:
        fans: list[tuple[int, list[int]]] = []
        for fan_id in range(FAN_ID_FIRST, FAN_ID_LAST + 1):
            count = self.wmi.call("GetFanSensors", (fan_id << 8) | 1)
            if not count or count > 8:
                continue
            sensors: list[int] = []
            for idx in range(min(count, 4)):
                sid = self.wmi.call(
                    "GetFanSensors", (idx << 16) | (fan_id << 8) | 2
                )
                if sid is not None and SENSOR_ID_FIRST <= sid <= SENSOR_ID_LAST:
                    sensors.append(sid)
            if sensors:
                fans.append((fan_id, sensors))
        self.fans = fans[:MAX_FANS]
        log.info("检测到风扇: %s", self.fans)

    def _role_index(self, role: str) -> int:
        return 0 if role == self.ROLE_CPU else 1

    def fan_id(self, role: str):
        idx = self._role_index(role)
        if idx >= len(self.fans):
            return None
        return self.fans[idx][0]

    def sensor_id(self, role: str):
        idx = self._role_index(role)
        if idx >= len(self.fans):
            return None
        sensors = self.fans[idx][1]
        return sensors[0] if sensors else None

    # -------- 遥测 --------
    def read_telemetry(self) -> dict:
        out = {
            "cpu_temp": None,
            "gpu_temp": None,
            "cpu_rpm": None,
            "gpu_rpm": None,
        }
        for role in (self.ROLE_CPU, self.ROLE_GPU):
            sid = self.sensor_id(role)
            if sid is not None:
                temp = self.wmi.call("Thermal_Information", (sid << 8) | 4)
                if temp is not None and 0 < temp <= 125:
                    out[f"{role}_temp"] = temp
            fid = self.fan_id(role)
            if fid is not None:
                rpm = self.wmi.call("Thermal_Information", (fid << 8) | 5)
                if rpm is not None and 0 <= rpm <= 9000:
                    out[f"{role}_rpm"] = rpm
        return out

    # -------- 模式切换 --------
    def _apply_profile(self, profile: int) -> bool:
        return self.wmi.call("Thermal_Control", ((profile & 0xFF) << 8) | 1) == 0

    def set_mode(self, mode: Mode) -> bool:
        with self._lock:
            if mode is Mode.BALANCED:
                if self._balanced_profile is None:
                    if self._apply_profile(PROFILE_BALANCED_USTT):
                        self._balanced_profile = PROFILE_BALANCED_USTT
                    else:
                        self._balanced_profile = PROFILE_BALANCED
                ok = self._apply_profile(self._balanced_profile)
            elif mode is Mode.GMODE:
                ok = self._apply_profile(PROFILE_GMODE)
            elif mode is Mode.CUSTOM:
                ok = self._apply_profile(PROFILE_CUSTOM)
            else:
                return False
            if ok:
                self.mode = mode
            log.info("切换模式 %s -> %s", mode.value, "成功" if ok else "失败")
            return ok

    # -------- 自定义风扇调速 --------
    def set_fan_percent(self, role: str, percent: int) -> bool:
        fid = self.fan_id(role)
        if fid is None:
            return False
        pct = max(0, min(100, int(percent)))
        arg = (pct << 16) | (fid << 8) | 2
        ok = self.wmi.call("Thermal_Control", arg) == 0
        log.info("设置 %s 风扇 %d%% -> %s", role, pct, "成功" if ok else "失败")
        return ok
