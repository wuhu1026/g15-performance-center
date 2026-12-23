# -*- coding: utf-8 -*-
"""版本信息、更新记录与在线更新检查。

更新源：GitHub Releases（https://github.com/wuhu1026/g15-performance-center/releases）
* 发布新版本时在 GitHub 创建 Release，标签形如 ``v1.4.0``，可附带新版
  ``G15性能中心.exe`` 资源；程序会自动读取最新发布并与本地版本比较。
* 找不到 Release 时退回读取 Tags（仅提示版本，不自动下载）。
* 网络失败一律抛出 UpdateError（带中文原因），不向界面抛底层异常。
"""
from __future__ import annotations

import json
import logging
import os
import re
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

log = logging.getLogger(__name__)

APP_VERSION = "1.3.0"
APP_VERSION_DATE = "2026-12-23"

GITHUB_REPO = "wuhu1026/g15-performance-center"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"
LATEST_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=10"
TAGS_API = f"https://api.github.com/repos/{GITHUB_REPO}/tags?per_page=30"
USER_AGENT = f"G15PerformanceCenter/{APP_VERSION}"

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# 本地更新记录（离线可看；最新版本的说明同时来自 GitHub Release）
CHANGELOG = [
    {
        "version": "1.3.0",
        "date": "2026-12-23",
        "title": "设置中心与在线更新",
        "items": [
            "顶部导航栏新增「设置」模块，内含「检查更新」与「更新记录」两个入口",
            "支持启动自动检查 + 手动检查更新：发现新版本时在顶部提示并弹窗说明，由你决定是否更新",
            "选择更新后可自动下载新版、替换并重启；选择「暂不更新」会记住选择，不重复打扰",
            "显卡直连面板改为只读状态展示，仅显示「已直连 / 混合 / 读不到」三种结果",
            "状态为「读不到」时不会误显示为未开启，并隐藏切换开关，避免误操作",
        ],
    },
    {
        "version": "1.2.0",
        "date": "2026-12-23",
        "title": "显卡直连（显示输出）切换",
        "items": [
            "新增显示输出卡片：读取戴尔 BIOS HybridGraphics 属性与 NVIDIA DDS 状态",
            "支持 BIOS 级切换（需重启）与 NVIDIA 动态显示切换（免重启热切换）",
            "提供 NVIDIA 显示设置入口，自动失败时给出手动 BIOS 步骤",
        ],
    },
    {
        "version": "1.1.0",
        "date": "2026-12-22",
        "title": "开机自启与体验修复",
        "items": [
            "新增开机自启开关：优先注册计划任务，失败时自动降级为启动文件夹快捷方式",
            "修复 G 键热键 / 高温保护 / 开机自启三个开关点击无响应的问题",
            "修复机型名称重复显示，优化 G 键提示文案",
        ],
    },
    {
        "version": "1.0.0",
        "date": "2026-12-22",
        "title": "首个版本",
        "items": [
            "直调 BIOS 散热接口（AWCCWmiMethodFunction）：平衡 / G 模式 / 自定义风扇",
            "CPU / GPU 温度环形仪表与实时风扇转速",
            "恢复 G 键全局热键，支持托盘运行、托盘通知与高温保护",
        ],
    },
]


class UpdateError(Exception):
    """更新检查 / 下载失败的友好错误。"""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


# ────────────────────────── 版本比较 ──────────────────────────
def parse_version(text) -> tuple[int, int, int, int]:
    nums = [int(x) for x in re.findall(r"\d+", str(text or ""))[:4]]
    while len(nums) < 4:
        nums.append(0)
    return tuple(nums)  # type: ignore[return-value]


def clean_version(text) -> str:
    return re.sub(r"^[vV\s]+", "", str(text or "").strip())


def is_newer(candidate, current=APP_VERSION) -> bool:
    return parse_version(candidate) > parse_version(current)


# ────────────────────────── 网络 ──────────────────────────
def _is_ssl_error(exc: BaseException) -> bool:
    if isinstance(exc, ssl.SSLError):
        return True
    reason = getattr(exc, "reason", None)
    if isinstance(reason, ssl.SSLError):
        return True
    text = f"{type(exc).__name__} {exc}".upper()
    return "SSL" in text or "CERTIFICATE" in text or "证书" in text


def _http_message(code: int, body: str = "") -> str:
    low = (body or "").lower()
    if code == 404:
        return "尚未发布新版本"
    if code in (403, 429):
        if "rate limit" in low or "abuse" in low:
            return "GitHub 接口请求过于频繁，请稍后再试"
        return f"GitHub 拒绝访问（HTTP {code}）"
    if code >= 500:
        return "GitHub 服务暂时不可用，请稍后再试"
    return f"GitHub 返回错误（HTTP {code}）"


def _urllib_json(url: str, timeout: float):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        return json.loads(raw.decode("utf-8", "replace"))


def _curl_json(url: str, timeout: float):
    curl = "curl.exe" if os.name == "nt" else "curl"
    proc = subprocess.run(
        [
            curl,
            "-s",
            "--ssl-no-revoke",
            "-L",
            "-m",
            str(max(4, int(timeout))),
            "-H",
            f"User-Agent: {USER_AGENT}",
            "-H",
            "Accept: application/vnd.github+json",
            "-w",
            "\n%{http_code}",
            url,
        ],
        capture_output=True,
        timeout=timeout + 6,
        creationflags=_CREATE_NO_WINDOW,
    )
    text = proc.stdout.decode("utf-8", "replace")
    body, _, code_text = text.rpartition("\n")
    try:
        code = int(code_text.strip())
    except ValueError:
        code = 0
    if code == 0:
        raise UpdateError("网络连接失败，请检查网络后重试")
    if code >= 400:
        raise UpdateError(_http_message(code, body), status=code)
    try:
        return json.loads(body)
    except ValueError as exc:
        raise UpdateError("服务器返回的数据格式异常") from exc


def _get_json(url: str, timeout: float = 8.0):
    try:
        return _urllib_json(url, timeout)
    except UpdateError:
        raise
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:
            pass
        raise UpdateError(_http_message(exc.code, body), status=exc.code) from exc
    except (TimeoutError, OSError) as exc:
        if _is_ssl_error(exc) and (os.name == "nt"):
            return _curl_json(url, timeout)
        if isinstance(exc, urllib.error.URLError) and not _is_ssl_error(exc):
            raise UpdateError("网络连接失败，请检查网络后重试") from exc
        if "timed out" in str(exc).lower():
            raise UpdateError("网络请求超时，请稍后重试") from exc
        if _is_ssl_error(exc) and os.name == "nt":
            return _curl_json(url, timeout)
        raise UpdateError("网络连接失败，请检查网络后重试") from exc
    except ValueError as exc:
        raise UpdateError("服务器返回的数据格式异常") from exc
    except Exception as exc:
        if os.name == "nt" and _is_ssl_error(exc):
            return _curl_json(url, timeout)
        raise UpdateError(f"网络请求失败：{exc}") from exc


# ────────────────────────── 解析发布信息 ──────────────────────────
def _pick_exe_asset(assets: list) -> dict | None:
    best = None
    best_score = -1
    for asset in assets or []:
        name = str(asset.get("name") or "")
        low = name.lower()
        if not low.endswith(".exe"):
            continue
        score = 0
        if "g15" in low:
            score += 100
        if "性能" in name or "performance" in low:
            score += 40
        if "setup" in low or "install" in low:
            score -= 10
        if score > best_score:
            best, best_score = asset, score
    if best is None and assets:
        # 没有 exe 时，若只有一个资源也可视为发布包
        return None
    return best


def _parse_release(rel: dict) -> dict:
    tag = str(rel.get("tag_name") or rel.get("name") or "").strip()
    version = clean_version(tag) or clean_version(rel.get("name"))
    assets = rel.get("assets") or []
    exe = _pick_exe_asset(assets) or {}
    return {
        "version": version,
        "tag": tag or f"v{version}",
        "title": str(rel.get("name") or f"v{version}"),
        "notes": str(rel.get("body") or ""),
        "page_url": str(rel.get("html_url") or RELEASES_PAGE),
        "exe_url": str(exe.get("browser_download_url") or ""),
        "exe_name": str(exe.get("name") or ""),
        "exe_size": int(exe.get("size") or 0),
        "published_at": str(rel.get("published_at") or rel.get("created_at") or "")[:10],
        "source": "release",
    }


def check_latest(timeout: float = 8.0) -> dict | None:
    """查询最新发布版本。无任何发布/标签时返回 None；网络异常抛 UpdateError。"""
    try:
        rel = _get_json(LATEST_API, timeout)
        if rel and not rel.get("draft") and not rel.get("prerelease"):
            return _parse_release(rel)
    except UpdateError as exc:
        if exc.status != 404:
            raise

    try:
        rels = _get_json(RELEASES_API, timeout)
    except UpdateError as exc:
        if exc.status != 404:
            raise
        rels = []
    rels = [
        r for r in (rels or [])
        if not r.get("draft") and not r.get("prerelease")
    ]
    if rels:
        newest = max(rels, key=lambda r: parse_version(r.get("tag_name") or r.get("name")))
        return _parse_release(newest)

    try:
        tags = _get_json(TAGS_API, timeout)
    except UpdateError as exc:
        if exc.status != 404:
            raise
        tags = []
    valid = [t for t in (tags or []) if parse_version(t.get("name")) > (0, 0, 0, 0)]
    if not valid:
        return None
    best = max(valid, key=lambda t: parse_version(t.get("name")))
    tag = str(best.get("name") or "").strip()
    version = clean_version(tag)
    return {
        "version": version,
        "tag": tag,
        "title": f"v{version}",
        "notes": "",
        "page_url": f"https://github.com/{GITHUB_REPO}/releases/tag/{tag}",
        "exe_url": "",
        "exe_name": "",
        "exe_size": 0,
        "published_at": "",
        "source": "tag",
    }


# ────────────────────────── 下载与安装 ──────────────────────────
def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def current_exe_path() -> str:
    if is_frozen():
        try:
            return os.path.abspath(sys.executable)
        except Exception:
            return ""
    return ""


def update_dir() -> str:
    path = os.path.join(tempfile.gettempdir(), "G15PerformanceCenter_update")
    os.makedirs(path, exist_ok=True)
    return path


def download_update(info: dict, progress=None) -> str:
    """下载新版 exe 到临时目录并返回路径。progress(done, total, pct) 可选。"""
    url = str(info.get("exe_url") or "")
    if not url:
        raise UpdateError("该版本没有可自动下载的安装包，请前往发布页面下载")
    ver = clean_version(info.get("version")) or "new"
    dest = os.path.join(update_dir(), f"G15PerformanceCenter_v{ver}.exe")
    tmp = dest + ".part"
    expected = int(info.get("exe_size") or 0)
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
    except OSError:
        pass

    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=25) as resp, open(tmp, "wb") as fh:
            total = int(resp.headers.get("Content-Length") or expected or 0)
            done = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if progress is not None:
                    pct = (done / total) if total else 0.0
                    progress(done, total, max(0.0, min(1.0, pct)))
    except Exception as exc:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        if os.name == "nt" and _is_ssl_error(exc):
            log.warning("urllib 下载遇 SSL 问题，改用 curl 重试: %s", exc)
            _download_with_curl(url, tmp, expected, progress)
        elif isinstance(exc, (TimeoutError, OSError)):
            raise UpdateError("下载超时或网络中断，请稍后重试") from exc
        else:
            raise UpdateError(f"下载失败：{exc}") from exc

    try:
        size = os.path.getsize(tmp)
    except OSError as exc:
        raise UpdateError("下载文件写入失败") from exc
    if size < 1024 * 1024:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise UpdateError("下载的文件不完整（体积异常）")
    if expected and size != expected:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise UpdateError(f"文件大小校验失败（收到 {size} 字节，应为 {expected} 字节）")
    try:
        os.replace(tmp, dest)
    except OSError as exc:
        raise UpdateError(f"无法保存下载文件：{exc}") from exc
    return dest


def _download_with_curl(url: str, tmp: str, expected: int, progress) -> None:
    curl = "curl.exe" if os.name == "nt" else "curl"
    try:
        proc = subprocess.Popen(
            [
                curl,
                "-L",
                "--ssl-no-revoke",
                "-s",
                "-m",
                "600",
                "-H",
                f"User-Agent: {USER_AGENT}",
                "-o",
                tmp,
                url,
            ],
            creationflags=_CREATE_NO_WINDOW,
        )
    except Exception as exc:
        raise UpdateError(f"无法启动下载：{exc}") from exc
    while proc.poll() is None:
        time.sleep(0.4)
        try:
            done = os.path.getsize(tmp)
        except OSError:
            done = 0
        if progress is not None and expected:
            progress(done, expected, max(0.0, min(1.0, done / expected)))
    if proc.returncode != 0:
        raise UpdateError(f"下载失败（下载工具返回 {proc.returncode}）")
    if progress is not None and expected:
        progress(expected, expected, 1.0)


_UPDATE_BATCH = (
    "@echo off\r\n"
    "setlocal\r\n"
    "set /a TRIES=0\r\n"
    ":wait\r\n"
    "ping -n 2 127.0.0.1 >nul\r\n"
    'move /y "%G15_TARGET%" "%G15_TARGET%.old" >nul 2>&1\r\n'
    "if errorlevel 1 goto again\r\n"
    "goto install\r\n"
    ":again\r\n"
    "set /a TRIES+=1\r\n"
    "if %TRIES% GEQ 45 goto failed\r\n"
    "goto wait\r\n"
    ":install\r\n"
    "ping -n 3 127.0.0.1 >nul\r\n"
    'copy /y "%G15_NEW%" "%G15_TARGET%" >nul 2>&1\r\n'
    "if errorlevel 1 goto failed\r\n"
    'start "" "%G15_TARGET%"\r\n'
    'del /f /q "%G15_NEW%" >nul 2>&1\r\n'
    'del /f /q "%G15_TARGET%.old" >nul 2>&1\r\n'
    "exit /b 0\r\n"
    ":failed\r\n"
    'echo failed > "%G15_LOG%"\r\n'
    'if exist "%G15_TARGET%.old" move /y "%G15_TARGET%.old" "%G15_TARGET%" >nul 2>&1\r\n'
    "exit /b 1\r\n"
)


def launch_update(new_exe: str) -> tuple[bool, str]:
    """启动替换脚本：等待本进程退出 → 备份旧文件 → 替换 → 启动新版本。"""
    target = current_exe_path()
    if not target:
        return False, "当前以源码方式运行，无法自动替换程序文件"
    if not new_exe or not os.path.isfile(new_exe):
        return False, "更新文件不存在或已被删除"
    workdir = os.path.dirname(new_exe)
    script = os.path.join(workdir, "apply_update.cmd")
    log_path = os.path.join(workdir, "apply_update.log")
    try:
        with open(script, "w", encoding="ascii", newline="") as fh:
            fh.write(_UPDATE_BATCH)
        env = dict(os.environ)
        env["G15_TARGET"] = target
        env["G15_NEW"] = new_exe
        env["G15_LOG"] = log_path
        subprocess.Popen(
            ["cmd.exe", "/c", script],
            env=env,
            cwd=workdir,
            creationflags=_CREATE_NO_WINDOW | 0x00000008,  # DETACHED_PROCESS
            close_fds=True,
        )
        return True, ""
    except Exception as exc:
        log.exception("启动更新脚本失败")
        return False, str(exc)


def cleanup_old_versions() -> None:
    """清理上次自动更新残留的备份文件（若旧版本仍在运行则跳过）。"""
    if not is_frozen():
        return
    target = current_exe_path()
    if not target:
        return
    old = target + ".old"
    try:
        if os.path.isfile(old):
            os.remove(old)
            log.info("已清理旧版本备份: %s", old)
    except OSError:
        pass


# ────────────────────────── 更新记录查询 ──────────────────────────
def changelog_entries() -> list[dict]:
    """返回按版本号倒序排列的更新记录。"""
    return sorted(CHANGELOG, key=lambda e: parse_version(e.get("version")), reverse=True)
