# -*- coding: utf-8 -*-
"""真实硬件探针：需以管理员身份运行，结果写入指定文件。"""
from __future__ import annotations

import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

OUT = os.path.join(os.path.dirname(HERE), "probe.txt")
for i, a in enumerate(sys.argv):
    if a == "--out" and i + 1 < len(sys.argv):
        OUT = sys.argv[i + 1]

_lines: list[str] = []


def log(*args) -> None:
    s = " ".join(str(a) for a in args)
    _lines.append(s)
    try:
        with open(OUT, "w", encoding="utf-8") as f:
            f.write("\n".join(_lines) + "\n")
    except Exception:
        pass


def main() -> None:
    import ctypes

    log("admin:", bool(ctypes.windll.shell32.IsUserAnAdmin()))
    if not ctypes.windll.shell32.IsUserAnAdmin():
        return
    from backend import Mode, ThermalBackend, read_device_info

    log("device:", read_device_info().label)
    b = ThermalBackend()
    log("fans:", b.fans)
    log("telemetry:", b.read_telemetry())
    for role in ("cpu", "gpu"):
        fid = b.fan_id(role)
        if fid is not None:
            pct = b.wmi.call("Thermal_Information", (fid << 8) | 6)
            log(f"{role}: fan_id={fid} sensor_id={b.sensor_id(role)} percent={pct}")
    log("GameShiftStatus(2):", b.wmi.call("GameShiftStatus", 2))
    log("GameShiftStatus(1):", b.wmi.call("GameShiftStatus", 1))
    # 尝试读取当前热模式（部分机型支持 op 0x03 返回当前 profile）
    log("Thermal_Information(0x03):", b.wmi.call("Thermal_Information", 0x03))

    if "--modes" in sys.argv:
        for name in ("gmode", "custom", "balanced"):
            mode = Mode(name)
            t0 = time.time()
            ok = b.set_mode(mode)
            dt = time.time() - t0
            log(f"set_mode({name}) ok={ok} dt={dt:.2f}s")
            time.sleep(0.5)
            log("  tel:", b.read_telemetry())
            if name == "custom":
                log("  set cpu 70:", b.set_fan_percent("cpu", 70))
                log("  set gpu 65:", b.set_fan_percent("gpu", 65))
                time.sleep(1.6)
                log("  tel after fans:", b.read_telemetry())
        log("final mode:", b.mode.value)
    log("PROBE DONE")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log("EXCEPTION\n" + traceback.format_exc())
