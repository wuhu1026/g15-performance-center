# -*- coding: utf-8 -*-
"""G15 性能中心 — 程序入口。"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys

# 源码目录加入搜索路径（PyInstaller 打包后同样适用）
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtNetwork import QLocalServer, QLocalSocket  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP_ID = "G15PerformanceCenter"
IPC_NAME = "G15PerformanceCenter_IPC_v1"


def appdata_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, APP_ID)


def setup_logging() -> None:
    try:
        os.makedirs(appdata_dir(), exist_ok=True)
        path = os.path.join(appdata_dir(), "app.log")
        handler = logging.handlers.RotatingFileHandler(
            path, maxBytes=256 * 1024, backupCount=1, encoding="utf-8"
        )
    except Exception:
        return
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    stream = sys.stderr
    if stream is not None:
        try:
            sh = logging.StreamHandler(stream)
            sh.setFormatter(handler.formatter)
            root.addHandler(sh)
        except Exception:
            pass


def notify_existing_instance() -> bool:
    """向已运行的实例发送“显示窗口”指令，成功说明已有实例。"""
    sock = QLocalSocket()
    sock.connectToServer(IPC_NAME)
    if not sock.waitForConnected(300):
        return False
    try:
        sock.write(b"show\n")
        sock.flush()
        sock.waitForBytesWritten(600)
        sock.disconnectFromServer()
    except Exception:
        pass
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--minimized", action="store_true", help="启动后只驻留托盘")
    parser.add_argument("--preview", metavar="DIR", help="离线渲染界面截图后退出")
    parser.add_argument("--selftest", metavar="DIR", help="连接真实硬件执行自检")
    parser.add_argument("-h", "--help", action="store_true")
    args, _unknown = parser.parse_known_args(argv)

    if args.help:
        print("G15 性能中心\n  --minimized   启动后只驻留系统托盘\n  --preview DIR 离线渲染界面截图\n  --selftest DIR 真实硬件自检")
        return 0

    if not args.preview and not args.selftest:
        setup_logging()
        try:
            import updater

            updater.cleanup_old_versions()
        except Exception:
            pass

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv[:1])
    app.setApplicationName("G15 性能中心")
    app.setApplicationDisplayName("G15 性能中心")
    app.setOrganizationName(APP_ID)
    app.setQuitOnLastWindowClosed(False)

    from icons import app_icon

    app.setWindowIcon(app_icon())

    if args.preview:
        from preview import run_preview

        return run_preview(app, args.preview)

    if args.selftest:
        setup_logging()
        from selftest import run_selftest

        return run_selftest(app, args.selftest)

    # 单实例：已有实例则唤出它的窗口后退出
    if notify_existing_instance():
        return 0
    QLocalServer.removeServer(IPC_NAME)
    server = QLocalServer()
    server.listen(IPC_NAME)

    from window import MainWindow

    win = MainWindow()
    win.start_backend()

    def on_new_connection() -> None:
        while server.hasPendingConnections():
            conn = server.nextPendingConnection()
            if conn is not None:
                if conn.waitForReadyRead(150):
                    conn.readAll()
                conn.disconnectFromServer()
                conn.deleteLater()
        win.bring_to_front()

    server.newConnection.connect(on_new_connection)
    app._ipc_server = server  # type: ignore[attr-defined]
    app._main_window = win  # type: ignore[attr-defined]

    if args.minimized:
        win.start_minimized()
    else:
        win.show_main()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
