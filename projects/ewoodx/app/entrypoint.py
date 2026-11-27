"""
WX — eWoodX Native Offline Desktop Application Entrypoint.

Run from repository root:
    python -m projects.ewoodx.app.entrypoint
    python -m projects.ewoodx.app.entrypoint --mode live
    python -m projects.ewoodx.app.entrypoint --mode simulation --demo

Zero browser, zero localhost HTTP server, zero internet required.
"""

from __future__ import annotations

import argparse
import ctypes
import datetime
import os
import sys
import tempfile
import traceback
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _write_launch_log(line: str, reset: bool = False) -> None:
    log_path = Path(tempfile.gettempdir()) / "wx_launcher.log"
    try:
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        mode = "w" if reset else "a"
        with log_path.open(mode, encoding="utf-8") as f:
            f.write(f"[{ts}] {line}\n")
    except Exception:
        pass


def _report_fatal_startup_error(exc: BaseException) -> None:
    """Log startup errors and display a native Windows popup (vital under pythonw)."""
    tb = traceback.format_exc()
    _write_launch_log(f"FATAL ERROR: {exc}")
    log_path = Path(tempfile.gettempdir()) / "wx_last_error.log"
    try:
        log_path.write_text(tb, encoding="utf-8")
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(
                0,
                f"WX failed to start:\n\n{exc}\n\nDetails saved to:\n{log_path}",
                "WX — eWoodX Startup Error",
                0x10,
            )
        except Exception:
            pass
    else:
        print(tb, file=sys.stderr)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="WX — eWoodX Native Offline Desktop Application")
    parser.add_argument(
        "--mode",
        choices=["live", "simulation"],
        default=None,
        help="Input source mode (overrides saved user setting).",
    )
    parser.add_argument(
        "--lang",
        choices=["en", "es", "nl"],
        default=None,
        help="Interface language (default: en).",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Start with progressive nesting sample loaded (simulation mode only).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    _write_launch_log(f"Launching WX via {sys.executable} (cwd={os.getcwd()})", reset=True)
    splash = None
    try:
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtGui import QIcon, QPixmap
        from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel

        assets_root = Path(__file__).resolve().parent / "assets"
        args = parse_args(argv)

        # Set clean Windows taskbar identity so WX gets its own custom icon
        if sys.platform == "win32":
            try:
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ewoodx.wx.desktop.1")
            except Exception:
                pass

        app = QApplication(sys.argv)
        app.setStyle("Fusion")
        app.setQuitOnLastWindowClosed(True)

        ico_path = assets_root / "wx_icon.ico"
        if ico_path.is_file():
            app.setWindowIcon(QIcon(str(ico_path)))

        # Instant minimal Swiss splash card (<0.2s) while heavy CAD/CV libs load
        splash = QFrame(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        splash.setStyleSheet(
            "QFrame { background: #F5F1E8; border: 2px solid #111111; }"
            "QLabel { color: #111111; border: none; font-family: 'Segoe UI', Arial; }"
        )
        slay = QHBoxLayout(splash)
        slay.setContentsMargins(20, 14, 24, 14)
        slay.setSpacing(12)
        if ico_path.is_file():
            ilbl = QLabel()
            ilbl.setPixmap(QPixmap(str(ico_path)).scaled(28, 28, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            slay.addWidget(ilbl)
        tlbl = QLabel("WX  —  Starting eWoodX...")
        tlbl.setStyleSheet("font-size: 13px; font-weight: 700; letter-spacing: 0.5px;")
        slay.addWidget(tlbl)
        splash.adjustSize()
        screen = app.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            splash.move(geo.center() - splash.rect().center())
        splash.show()
        app.processEvents()
        _write_launch_log("Splash shown; importing core modules...")

        from projects.ewoodx.config import DESIGN_APP_NAME
        from projects.ewoodx.app.main_window import EWoodXMainWindow
        from projects.ewoodx.app.ui.theme import SWISS_QSS

        app.setApplicationName(DESIGN_APP_NAME)
        app.setStyleSheet(SWISS_QSS)

        window = EWoodXMainWindow(
            input_mode=args.mode,
            start_with_demo=bool(args.demo),
            lang=args.lang,
        )
        # Show main window BEFORE closing splash so quitOnLastWindowClosed never fires!
        window.showNormal()
        if sys.platform == "win32":
            try:
                hwnd = int(window.winId())
                ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE / visible even if launched hidden
                ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
        window.raise_()
        window.activateWindow()
        if splash is not None:
            splash.close()
            splash = None
        _write_launch_log(f"MainWindow visible (mode={window.session.input_mode}, lang={window.lang})")

        # Optional automated smoke-test auto-close (disabled in normal use)
        smoke_ms = os.environ.get("WX_SMOKE_EXIT_MS", "").strip()
        if smoke_ms.isdigit() and int(smoke_ms) > 0:
            QTimer.singleShot(int(smoke_ms), window.close)

        exit_code = app.exec()
        _write_launch_log(f"Exited cleanly (code={exit_code})")
        sys.exit(exit_code)
    except SystemExit:
        raise
    except Exception as exc:
        if splash is not None:
            try:
                splash.close()
            except Exception:
                pass
        _report_fatal_startup_error(exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
