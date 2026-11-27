"""
WX — eWoodX Native Operator Desktop Application Window.

Faithfully implements the beloved Swiss Split-View workshop UI natively in PySide6
(100% offline, zero browser, zero localhost) directly on top of Prottay's
compartmentalized `projects/ewoodx/` & `framework/design/` architecture:

  - Top Bar: [WX] eWoodX · Board Size · [Progress Bar %] · [SIM/LIVE]
             Center Tabs: Split (default) | Table | Projector | Parts [N] (LAST!)
             Right: + New | EN · ES · NL | Settings (≡) | Graceful Close (×)
  - Center Split View (50/50 default):
      LEFT:  Pure-white architectural Drafting Table with floating TABLE pill,
             floating tool strip (Snap, Lock, Center/Auto-Nest, Rotate, Undo),
             floating element transform pill, and zoom (− 100% +)
      RIGHT: Pure pitch-black live Projector View with PROJECTOR pill, 60fps
             drag sync, Vector/Calibrated toggle, and Monitor-2 fullscreen pop-out
  - Parts Tab (LAST tab): 50/50 split Assembly Blueprint + Squared Cut List
  - Bottom Giant Workshop Action Bar:
      [Scan] [↺]  |  [Upload]  |  [< Back] [#N %] [Next >]  |  [▷ Send] [⊘]
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from projects.ewoodx.config import (
    DESIGN_APP_NAME as APP_NAME,
    DESIGN_WINDOW_HEIGHT as WINDOW_DEFAULT_HEIGHT,
    DESIGN_WINDOW_WIDTH as WINDOW_DEFAULT_WIDTH,
    ENABLE_SYNCHRONIZATION,
)
from projects.ewoodx.operations.design.settings_store import (
    load_user_settings,
    save_user_settings,
)
from projects.ewoodx.operations.design_composer import (
    EWoodXDesignComposer as WXDesignSession,
)
from projects.ewoodx.app.i18n import tr

ASSETS_ROOT = Path(__file__).resolve().parent / "assets"
from projects.ewoodx.app.process_manager import ProcessManager
from projects.ewoodx.app.ui import (
    DraftingCanvasWidget,
    MasterSettingsDialog,
    OperatorSettingsDialog,
    PartsListWidget,
    ProjectorPreviewWidget,
    make_swiss_icon,
)
from projects.ewoodx.app.window_embedder import NativeWindowEmbedder


class ScalePromptDialog(QDialog):
    """Focused modal prompting real-world scale for PDF or raster Image imports."""

    def __init__(self, design: dict[str, Any], lang: str = "en", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.lang = lang
        self.design = design
        self.result_mode: str = "1to1"
        self.result_scale: float = 1.0
        self.result_target_w: float | None = None

        self.setWindowTitle(tr(lang, "scale_prompt_title"))
        self.setModal(True)
        self.setFixedWidth(440)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        fmt = design.get("file_format", "pdf")
        if fmt == "pdf":
            msg = tr(lang, "scale_prompt_pdf", w=design["base_width_mm"], h=design["base_height_mm"])
        else:
            msg = tr(
                lang,
                "scale_prompt_img",
                w=design.get("raster_width_px", design["base_width_mm"]),
                h=design.get("raster_height_px", design["base_height_mm"]),
            )
        lbl = QLabel(msg)
        lbl.setWordWrap(True)
        lay.addWidget(lbl)

        form = QFormLayout()
        self.spin_w = QDoubleSpinBox()
        self.spin_w.setRange(10.0, 10000.0)
        self.spin_w.setSuffix(" mm")
        self.spin_w.setValue(max(50.0, float(design["base_width_mm"])))

        self.spin_scale = QDoubleSpinBox()
        self.spin_scale.setRange(0.01, 100.0)
        self.spin_scale.setDecimals(3)
        self.spin_scale.setValue(1.0)

        self.spin_w.valueChanged.connect(self._on_w_changed)
        self.spin_scale.valueChanged.connect(self._on_s_changed)

        form.addRow(tr(lang, "settings_target_w") + ":", self.spin_w)
        form.addRow(tr(lang, "settings_scale") + ":", self.spin_scale)
        lay.addLayout(form)

        row = QHBoxLayout()
        if fmt == "pdf":
            b_1to1 = QPushButton(tr(lang, "scale_keep_1to1"))
            b_1to1.clicked.connect(self._accept_1to1)
            row.addWidget(b_1to1)
        row.addStretch()
        b_apply = QPushButton(tr(lang, "scale_apply"))
        b_apply.setProperty("role", "primary")
        b_apply.clicked.connect(self._accept_custom)
        row.addWidget(b_apply)
        lay.addLayout(row)

    def _on_w_changed(self, w: float) -> None:
        base_w = max(1e-3, float(self.design["base_width_mm"]))
        self.spin_scale.blockSignals(True)
        self.spin_scale.setValue(w / base_w)
        self.spin_scale.blockSignals(False)

    def _on_s_changed(self, s: float) -> None:
        base_w = max(1e-3, float(self.design["base_width_mm"]))
        self.spin_w.blockSignals(True)
        self.spin_w.setValue(base_w * s)
        self.spin_w.blockSignals(False)

    def _accept_1to1(self) -> None:
        self.result_mode = "1to1"
        self.result_scale = 1.0
        self.accept()

    def _accept_custom(self) -> None:
        self.result_mode = "custom"
        self.result_scale = float(self.spin_scale.value())
        self.result_target_w = float(self.spin_w.value())
        self.accept()


class EWoodXMainWindow(QMainWindow):
    """Primary native desktop application window for WX — eWoodX."""

    _session_updated_signal = Signal(dict)

    def __init__(
        self,
        input_mode: str | None = None,
        start_with_demo: bool = False,
        lang: str | None = None,
    ) -> None:
        super().__init__()
        self.user_settings = load_user_settings()
        self.lang: str = (lang or self.user_settings.get("language") or "en").lower()
        if self.lang not in ("en", "es", "nl"):
            self.lang = "en"

        self.setWindowTitle(APP_NAME)
        self.resize(WINDOW_DEFAULT_WIDTH, WINDOW_DEFAULT_HEIGHT)
        ico_path = ASSETS_ROOT / "wx_icon.ico"
        if ico_path.is_file():
            self.setWindowIcon(QIcon(str(ico_path)))

        self.closing = False
        self._log_history: list[str] = []
        self._active_tab_idx = 0  # 0=Split (default!), 1=Table, 2=Projector, 3=Parts (LAST!)
        self._sim_board_cycle_idx = 0
        self._show_aruco = bool(self.user_settings.get("show_aruco_keepout", True))
        self._show_fov = bool(self.user_settings.get("show_projector_fov", True))
        self._show_parallax = bool(self.user_settings.get("show_parallax_vectors", True))

        # Prottay's native infrastructure preserved directly
        self.embedder = NativeWindowEmbedder()
        self.process_manager = ProcessManager(self)
        self._setup_prottay_processes()

        # Core pure-Python session engine
        self.session = WXDesignSession(input_mode=input_mode, start_with_demo=start_with_demo)
        self._session_updated_signal.connect(self._apply_snapshot_on_ui)
        self.session.add_listener(self._session_updated_signal.emit)

        self._build_ui()
        self._setup_shortcuts()
        self._retranslate()
        self._apply_snapshot_on_ui(self.session.get_state_snapshot())

    # -----------------------------------------------------------------
    # Prottay Managed Processes (ProcessManager)
    # -----------------------------------------------------------------

    def _setup_prottay_processes(self) -> None:
        specs = [
            ("stream_host", "projects.ewoodx.entrypoints.stream_host_entrypoint", 5000),
            ("sensing_stream", "projects.ewoodx.entrypoints.sensing_entrypoint_stream", 5000),
            ("projector_stream", "projects.ewoodx.entrypoints.projector_entrypoint_stream", 4000),
            ("cal_proj_manual", "projects.ewoodx.operations.calibrate_projector_corners", 3000),
            ("cal_proj_auto", "projects.ewoodx.operations.calibrate_projector_auto", 3000),
            ("tune_camera", "projects.ewoodx.operations.tune_angetube_camera", 3000),
            ("cal_cam_extrinsic", "projects.ewoodx.operations.calibrate_angetube_extrinsic", 3000),
            ("cal_cam_intrinsic", "projects.ewoodx.operations.calibrate_angetube_intrinsic", 3000),
        ]
        for pid, mod, timeout in specs:
            proc = self.process_manager.register(process_id=pid, module=mod, shutdown_timeout_ms=timeout)
            if pid == "stream_host":
                proc.set_shutdown_callback(lambda p=proc: p.send_input("shutdown"))

        self.process_manager.output_received.connect(self._on_process_output)
        self.process_manager.all_stopped.connect(self._on_all_processes_stopped)

    def _on_process_output(self, process_id: str, output: str) -> None:
        for line in output.splitlines():
            if line.strip():
                self._log_history.append(f"[{process_id.upper()}] {line}")
        if len(self._log_history) > 1000:
            self._log_history = self._log_history[-600:]

    def handle_process_action(self, process_id: str, action: str) -> None:
        if action == "stop":
            self.process_manager.stop(process_id)
            return

        args: list[str] = []
        if process_id == "stream_host":
            args = ["--app-mode"]
        elif process_id == "sensing_stream":
            args = [
                "--workspace-mode", "last",
                "--entry-mode", "latest",
                "--equipment", self.session.equipment,
                "--segmentation-mode", self.session.segmentation_mode,
                "--enable-streaming",
                "--enable-synchronization" if ENABLE_SYNCHRONIZATION else "--disable-synchronization",
            ]
        self.process_manager.start(process_id, arguments=args)

    # -----------------------------------------------------------------
    # UI Construction (Classic Swiss Split Layout)
    # -----------------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 1. Classic Swiss Top Header Bar (52px) ----
        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        top_bar.setFixedHeight(52)
        tlay = QHBoxLayout(top_bar)
        tlay.setContentsMargins(16, 0, 14, 0)
        tlay.setSpacing(10)

        # Left Brand + Live Board Size + Coverage Meter + Mode Pill
        logo_lbl = QLabel()
        ico_path = ASSETS_ROOT / "wx_icon.ico"
        if ico_path.is_file():
            logo_lbl.setPixmap(
                QPixmap(str(ico_path)).scaled(
                    24, 24, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
            )
        brand_lbl = QLabel("eWoodX")
        brand_lbl.setStyleSheet("font-size: 15px; font-weight: 800; letter-spacing: 0.2px;")

        self.hdr_board_lbl = QLabel("·  —")
        self.hdr_board_lbl.setStyleSheet(
            "font-family: 'Consolas', monospace; font-size: 11px; color: #7A766E;"
        )

        # Compact coverage progress bar box ([███░░░] 36%)
        prog_box = QFrame()
        prog_box.setStyleSheet("background-color: #FAF8F3; border: 1px solid #DFDBD2; border-radius: 2px;")
        prog_box.setFixedHeight(24)
        pbox_lay = QHBoxLayout(prog_box)
        pbox_lay.setContentsMargins(8, 2, 8, 2)
        pbox_lay.setSpacing(8)
        self.hdr_prog_bar = QProgressBar()
        self.hdr_prog_bar.setRange(0, 100)
        self.hdr_prog_bar.setValue(0)
        self.hdr_prog_bar.setTextVisible(False)
        self.hdr_prog_bar.setFixedSize(46, 5)
        self.hdr_prog_bar.setStyleSheet(
            "QProgressBar { background-color: #E3DFD6; border: none; }"
            "QProgressBar::chunk { background-color: #111111; }"
        )
        self.hdr_prog_lbl = QLabel("0%")
        self.hdr_prog_lbl.setStyleSheet("font-family: 'Consolas', monospace; font-size: 11px; font-weight: 700; border: none;")
        pbox_lay.addWidget(self.hdr_prog_bar)
        pbox_lay.addWidget(self.hdr_prog_lbl)

        self.mode_pill = QPushButton("SIM")
        self.mode_pill.setObjectName("ModePillBtn")
        self.mode_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mode_pill.clicked.connect(self._open_settings)

        tlay.addWidget(logo_lbl)
        tlay.addWidget(brand_lbl)
        tlay.addWidget(self.hdr_board_lbl)
        tlay.addWidget(prog_box)
        tlay.addWidget(self.mode_pill)
        tlay.addStretch(1)

        # Center 4 Tabs: Split | Table | Projector | Parts [N] (Parts ALWAYS LAST!)
        self.tab_buttons: list[QPushButton] = []
        for idx in range(4):
            tb = QPushButton()
            tb.setProperty("role", "tab")
            tb.setProperty("active", idx == 0)
            tb.setCursor(Qt.CursorShape.PointingHandCursor)
            tb.clicked.connect(lambda _=False, i=idx: self._switch_tab(i))
            self.tab_buttons.append(tb)
            tlay.addWidget(tb)

        tlay.addStretch(1)

        # Right Cluster: + New | Segmented EN|ES|NL | Menu (≡) | Close (×)
        self.btn_new = QPushButton()
        self.btn_new.setIcon(make_swiss_icon("new", size=14))
        self.btn_new.setFixedHeight(30)
        self.btn_new.clicked.connect(self._on_new_project)
        tlay.addWidget(self.btn_new)

        lang_wrap = QHBoxLayout()
        lang_wrap.setSpacing(0)
        lang_wrap.setContentsMargins(0, 0, 0, 0)
        self.lang_buttons: dict[str, QPushButton] = {}
        for code in ("en", "es", "nl"):
            lb = QPushButton(code.upper())
            lb.setProperty("role", "lang")
            lb.setProperty("active", code == self.lang)
            lb.setFixedHeight(30)
            lb.clicked.connect(lambda _=False, c=code: self._set_language(c))
            self.lang_buttons[code] = lb
            lang_wrap.addWidget(lb)
        tlay.addLayout(lang_wrap)

        self.btn_settings = QPushButton()
        self.btn_settings.setIcon(make_swiss_icon("settings"))
        self.btn_settings.setProperty("role", "header_icon")
        self.btn_settings.clicked.connect(self._open_settings)
        tlay.addWidget(self.btn_settings)

        self.btn_close = QPushButton("×")
        self.btn_close.setProperty("role", "close")
        self.btn_close.clicked.connect(self._request_app_close)
        tlay.addWidget(self.btn_close)

        root.addWidget(top_bar)

        # ---- 2. Conditional Hardware Guardrail Banner (ONLY visible on real warnings!) ----
        self.phys_banner = QFrame()
        self.phys_banner.setObjectName("WarningBanner")
        self.phys_banner.setProperty("severity", "ok")
        self.phys_banner.setFixedHeight(28)
        self.phys_banner.hide()
        pblay = QHBoxLayout(self.phys_banner)
        pblay.setContentsMargins(16, 0, 16, 0)
        self.phys_lbl = QLabel()
        self.phys_lbl.setStyleSheet("font-size: 11px; font-weight: 700;")
        pblay.addWidget(self.phys_lbl, stretch=1)
        root.addWidget(self.phys_banner)

        # ---- 3. Main Workspace Stack (Page 0 = Split/Table/Projector, Page 1 = Parts) ----
        self.stack = QStackedWidget()

        # Page 0: Classic 50/50 QSplitter (Left = Table Canvas + Floating Tools, Right = Dark Projector)
        self.split_view = QSplitter(Qt.Orientation.Horizontal)
        self.split_view.setHandleWidth(1)

        # Left Table Container with floating overlays
        self.table_container = QWidget()
        tclay = QVBoxLayout(self.table_container)
        tclay.setContentsMargins(0, 0, 0, 0)
        self.canvas = DraftingCanvasWidget(self.table_container)
        self.canvas.set_overlay_flags(self._show_aruco, self._show_fov, self._show_parallax)
        self.canvas.design_translated.connect(
            lambda dx, dy: self.session.update_transform(delta_x_mm=dx, delta_y_mm=dy)
        )
        self.canvas.element_selected.connect(lambda eid: self.session.set_selected_element(eid))
        self.canvas.element_transformed.connect(
            lambda eid, dx, dy, drot, sf: self.session.edit_design_element(
                elem_id=eid,
                action="transform",
                delta_x_mm=dx,
                delta_y_mm=dy,
                delta_rotation_deg=drot,
                scale_factor=sf,
            )
        )
        self.canvas.element_delete_requested.connect(self._delete_element_by_id)
        self.canvas.undo_requested.connect(self._undo_design_edit)
        self.canvas.file_dropped.connect(self._load_file_from_path)
        self.canvas.cursor_world_moved.connect(self._on_cursor_moved)
        self.canvas.zoom_changed.connect(self._on_zoom_changed)
        tclay.addWidget(self.canvas)

        # Floating Top-Left Pill: TABLE · 1100 × 800 MM
        self.table_pill = QFrame(self.table_container)
        self.table_pill.setObjectName("FloatingPill")
        tplay = QHBoxLayout(self.table_pill)
        tplay.setContentsMargins(10, 5, 10, 5)
        self.table_pill_lbl = QLabel("TABLE · 1780 × 1040 MM")
        self.table_pill_lbl.setStyleSheet(
            "font-family: 'Consolas', monospace; font-size: 11px; font-weight: 700; letter-spacing: 0.6px; border: none;"
        )
        tplay.addWidget(self.table_pill_lbl)

        # Floating Top-Right Compact Swiss Tool Strip (Snap | Lock | Auto-Nest | Rotate +90° | Undo)
        self.tools_strip = QFrame(self.table_container)
        self.tools_strip.setObjectName("FloatingPill")
        tslay = QHBoxLayout(self.tools_strip)
        tslay.setContentsMargins(0, 0, 0, 0)
        tslay.setSpacing(0)

        self.btn_snap = QPushButton()
        self.btn_snap.setProperty("role", "tool")
        self.btn_snap.clicked.connect(self._toggle_snap_enabled)

        self.btn_lock = QPushButton()
        self.btn_lock.setProperty("role", "tool")
        self.btn_lock.setIcon(make_swiss_icon("lock"))
        self.btn_lock.clicked.connect(self._toggle_lock)

        self.btn_nest = QPushButton()
        self.btn_nest.setProperty("role", "tool")
        self.btn_nest.setIcon(make_swiss_icon("center"))
        self.btn_nest.clicked.connect(lambda: self.session.auto_nest())

        self.btn_rot90 = QPushButton()
        self.btn_rot90.setProperty("role", "tool")
        self.btn_rot90.setIcon(make_swiss_icon("rotate"))
        self.btn_rot90.setToolTip("Rotate design +90°")
        self.btn_rot90.clicked.connect(self._rotate_design_90)

        self.btn_undo = QPushButton()
        self.btn_undo.setProperty("role", "tool")
        self.btn_undo.setIcon(make_swiss_icon("undo"))
        self.btn_undo.clicked.connect(self._undo_design_edit)

        for b in (self.btn_snap, self.btn_lock, self.btn_nest, self.btn_rot90, self.btn_undo):
            tslay.addWidget(b)

        # Floating Bottom-Center Element Transform Bar (exact match to elem_select_gizmo_es.png!)
        self.elem_bar = QFrame(self.table_container)
        self.elem_bar.setObjectName("FloatingElemBar")
        self.elem_bar.hide()
        elay = QHBoxLayout(self.elem_bar)
        elay.setContentsMargins(8, 4, 8, 4)
        elay.setSpacing(4)
        self.elem_lbl = QLabel("P01")
        self.elem_lbl.setStyleSheet("font-family: 'Consolas', monospace; font-size: 11px; font-weight: 700; padding-right: 6px; border: none;")

        btn_r15 = QPushButton("+15°")
        btn_r15.clicked.connect(lambda: self._quick_transform_selected(rot=15.0))
        btn_r90 = QPushButton("90°")
        btn_r90.clicked.connect(lambda: self._quick_transform_selected(rot=90.0))
        btn_sm = QPushButton("−10%")
        btn_sm.clicked.connect(lambda: self._quick_transform_selected(scale=0.9))
        btn_sp = QPushButton("+10%")
        btn_sp.clicked.connect(lambda: self._quick_transform_selected(scale=1.1))

        self.btn_elem_undo = QPushButton()
        self.btn_elem_undo.setIcon(make_swiss_icon("undo", size=14))
        self.btn_elem_undo.clicked.connect(self._undo_design_edit)

        self.btn_elem_del = QPushButton("Del")
        self.btn_elem_del.setIcon(make_swiss_icon("trash", color="#C9332B", size=14))
        self.btn_elem_del.setStyleSheet("color: #C9332B; border-color: #E7B8B5;")
        self.btn_elem_del.clicked.connect(self._delete_selected_element)

        for w in (self.elem_lbl, btn_r15, btn_r90, btn_sm, btn_sp, self.btn_elem_undo, self.btn_elem_del):
            elay.addWidget(w)

        # Floating Bottom-Right Zoom Pill (− | 100% | +)
        self.zoom_pill = QFrame(self.table_container)
        self.zoom_pill.setObjectName("FloatingPill")
        zlay = QHBoxLayout(self.zoom_pill)
        zlay.setContentsMargins(0, 0, 0, 0)
        zlay.setSpacing(0)
        btn_zm = QPushButton("−")
        btn_zm.setProperty("role", "tool")
        btn_zm.clicked.connect(self.canvas.zoom_out)
        self.zoom_lbl = QPushButton("100%")
        self.zoom_lbl.setStyleSheet(
            "border: none; font-family: 'Consolas', monospace; font-size: 11px; font-weight: 700; padding: 0 8px; background: #FFFFFF;"
        )
        self.zoom_lbl.clicked.connect(self.canvas.reset_view)
        btn_zp = QPushButton("+")
        btn_zp.setProperty("role", "tool")
        btn_zp.clicked.connect(self.canvas.zoom_in)
        zlay.addWidget(btn_zm)
        zlay.addWidget(self.zoom_lbl)
        zlay.addWidget(btn_zp)

        # Right Projector Pane (pure dark vector + calibrated output)
        self.projector_view = ProjectorPreviewWidget()
        self.projector_view.toggle_blank_requested.connect(lambda: self.session.toggle_projection())
        self.canvas.drag_preview_changed.connect(self.projector_view.set_drag_preview)

        self.split_view.addWidget(self.table_container)
        self.split_view.addWidget(self.projector_view)
        self.split_view.setSizes([720, 720])
        self.split_view.splitterMoved.connect(lambda *_: self._reposition_table_overlays())

        # Page 1: Classic Split Assembly Parts Tab (LAST TAB!)
        self.parts_view = PartsListWidget()
        self.parts_view.part_toggled.connect(lambda pid, ready: self.session.toggle_part_prepared(pid, ready))
        self.parts_view.part_selected.connect(self._select_part_on_table)
        self.parts_view.export_csv_requested.connect(self._export_parts_csv)

        self.stack.addWidget(self.split_view)
        self.stack.addWidget(self.parts_view)
        root.addWidget(self.stack, stretch=1)

        # ---- 4. Thin Micro-Status Strip (X 0.0 · Y 0.0 mm  ...  Hint) ----
        micro_bar = QFrame()
        micro_bar.setObjectName("MicroBar")
        micro_bar.setFixedHeight(24)
        mlay = QHBoxLayout(micro_bar)
        mlay.setContentsMargins(14, 0, 14, 0)
        self.coord_lbl = QLabel("X 0.0 · Y 0.0 mm")
        self.coord_lbl.setStyleSheet("font-family: 'Consolas', monospace; font-size: 11px; color: #7A766E;")
        self.phys_specs_lbl = QLabel("")
        self.phys_specs_lbl.setStyleSheet("font-family: 'Consolas', monospace; font-size: 10px; color: #A09B92;")
        self.hint_lbl = QLabel()
        self.hint_lbl.setStyleSheet("font-size: 11px; color: #7A766E;")
        mlay.addWidget(self.coord_lbl)
        mlay.addSpacing(14)
        mlay.addWidget(self.phys_specs_lbl)
        mlay.addStretch()
        mlay.addWidget(self.hint_lbl)
        root.addWidget(micro_bar)

        # ---- 5. Giant Classic Swiss Bottom Workshop Dock ----
        dock = QFrame()
        dock.setObjectName("BottomDock")
        dock.setFixedHeight(98)
        dlay = QHBoxLayout(dock)
        dlay.setContentsMargins(14, 8, 14, 10)
        dlay.setSpacing(12)

        # Group 1: [Scan] [↺ Re-Scan] + board dims caption
        g1 = QVBoxLayout()
        g1.setSpacing(4)
        g1_row = QHBoxLayout()
        g1_row.setSpacing(6)
        self.btn_scan = QPushButton("Scan")
        self.btn_scan.setProperty("role", "dock")
        self.btn_scan.setIcon(make_swiss_icon("scan"))
        self.btn_scan.clicked.connect(self._on_scan_clicked)

        self.btn_rescan = QPushButton()
        self.btn_rescan.setProperty("role", "dock_square")
        self.btn_rescan.setIcon(make_swiss_icon("rescan"))
        self.btn_rescan.clicked.connect(self._on_rescan_clicked)
        g1_row.addWidget(self.btn_scan, stretch=1)
        g1_row.addWidget(self.btn_rescan)
        g1.addLayout(g1_row)

        g1_cap = QHBoxLayout()
        self.cap_board_dim = QLabel("—")
        self.cap_board_dim.setStyleSheet("font-family: 'Consolas', monospace; font-size: 11px; font-weight: 700;")
        self.cap_board_meta = QLabel("")
        self.cap_board_meta.setStyleSheet("font-family: 'Consolas', monospace; font-size: 11px; color: #7A766E;")
        g1_cap.addWidget(self.cap_board_dim)
        g1_cap.addStretch()
        g1_cap.addWidget(self.cap_board_meta)
        g1.addLayout(g1_cap)

        # Group 2: [↑ Upload] + design size + quick samples + [1:1] badge
        g2 = QVBoxLayout()
        g2.setSpacing(4)
        self.btn_load = QPushButton("Upload")
        self.btn_load.setProperty("role", "dock")
        self.btn_load.setIcon(make_swiss_icon("upload"))
        self.btn_load.clicked.connect(self._open_design_file_dialog)
        g2.addWidget(self.btn_load)

        g2_cap = QHBoxLayout()
        g2_cap.setSpacing(4)
        self.cap_design_dim = QLabel("—")
        self.cap_design_dim.setStyleSheet("font-family: 'Consolas', monospace; font-size: 11px; font-weight: 700;")
        g2_cap.addWidget(self.cap_design_dim)
        g2_cap.addStretch()

        self.sample_links_wrap = QWidget()
        slay = QHBoxLayout(self.sample_links_wrap)
        slay.setContentsMargins(0, 0, 0, 0)
        slay.setSpacing(2)
        for lbl_txt, sample_key in (
            ("DXF", "mosaic_large_dxf"),
            ("ASM", "assembly_frame_dxf"),
            ("PDF", "blueprint_pdf"),
            ("IMG", "stencil_png"),
        ):
            sb = QPushButton(lbl_txt)
            sb.setProperty("role", "micro_link")
            sb.setCursor(Qt.CursorShape.PointingHandCursor)
            sb.clicked.connect(lambda _=False, k=sample_key: self._load_sim_sample(k))
            slay.addWidget(sb)
        g2_cap.addWidget(self.sample_links_wrap)

        self.scale_badge = QLabel("1:1")
        self.scale_badge.setStyleSheet(
            "font-family: 'Consolas', monospace; font-size: 10px; font-weight: 700; "
            "color: #1F7A4C; border: 1px solid #86CFA9; background-color: #E7F6EE; padding: 0px 4px;"
        )
        g2_cap.addWidget(self.scale_badge)
        g2.addLayout(g2_cap)

        # Group 3: [< Back] | [#2 / 36%] | [Next >] + done / joint cut caption
        g3 = QVBoxLayout()
        g3.setSpacing(4)
        g3_row = QHBoxLayout()
        g3_row.setSpacing(6)

        self.btn_back = QPushButton("Back")
        self.btn_back.setProperty("role", "dock")
        self.btn_back.setIcon(make_swiss_icon("back"))
        self.btn_back.clicked.connect(lambda: self.session.undo_last_board())

        self.board_counter_card = QFrame()
        self.board_counter_card.setFixedSize(56, 50)
        self.board_counter_card.setStyleSheet("background-color: #FAF8F3; border: 1px solid #DFDBD2; border-radius: 2px;")
        bclay = QVBoxLayout(self.board_counter_card)
        bclay.setContentsMargins(2, 6, 2, 6)
        bclay.setSpacing(1)
        self.counter_num_lbl = QLabel("#1")
        self.counter_num_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.counter_num_lbl.setStyleSheet("font-family: 'Consolas', monospace; font-size: 12px; font-weight: 800; border: none;")
        self.counter_pct_lbl = QLabel("0%")
        self.counter_pct_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.counter_pct_lbl.setStyleSheet("font-family: 'Consolas', monospace; font-size: 10px; color: #7A766E; border: none;")
        bclay.addWidget(self.counter_num_lbl)
        bclay.addWidget(self.counter_pct_lbl)

        self.btn_next = QPushButton("Next")
        self.btn_next.setProperty("role", "dock")
        self.btn_next.setIcon(make_swiss_icon("next"))
        self.btn_next.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.btn_next.clicked.connect(lambda: self.session.commit_current_board())

        g3_row.addWidget(self.btn_back, stretch=1)
        g3_row.addWidget(self.board_counter_card)
        g3_row.addWidget(self.btn_next, stretch=1)
        g3.addLayout(g3_row)

        g3_cap = QHBoxLayout()
        self.cap_done_lbl = QLabel("0 done")
        self.cap_done_lbl.setStyleSheet("font-family: 'Consolas', monospace; font-size: 11px; color: #7A766E;")
        self.cap_cut_lbl = QLabel("")
        self.cap_cut_lbl.setStyleSheet("font-family: 'Consolas', monospace; font-size: 11px; color: #7A766E;")
        g3_cap.addWidget(self.cap_done_lbl)
        g3_cap.addStretch()
        g3_cap.addWidget(self.cap_cut_lbl)
        g3.addLayout(g3_cap)

        # Group 4: [▷ Send] (solid black giant!) + [⊘ Blank]
        g4 = QVBoxLayout()
        g4.setSpacing(4)
        g4_row = QHBoxLayout()
        g4_row.setSpacing(6)

        self.btn_project = QPushButton("Send")
        self.btn_project.setProperty("role", "dock_send")
        self.btn_project.setIcon(make_swiss_icon("send", color="#FFFFFF"))
        self.btn_project.clicked.connect(self._on_send_clicked)

        self.btn_blank = QPushButton()
        self.btn_blank.setProperty("role", "dock_blank")
        self.btn_blank.setIcon(make_swiss_icon("blank", color="#C9332B"))
        self.btn_blank.clicked.connect(lambda: self.session.toggle_projection(blanked=True))

        g4_row.addWidget(self.btn_project, stretch=1)
        g4_row.addWidget(self.btn_blank)
        g4.addLayout(g4_row)

        # Spacer line to align bottom captions uniformly
        g4_cap = QLabel("")
        g4_cap.setStyleSheet("font-size: 11px;")
        g4.addWidget(g4_cap)

        dlay.addLayout(g1, stretch=22)
        dlay.addLayout(g2, stretch=24)
        dlay.addLayout(g3, stretch=30)
        dlay.addLayout(g4, stretch=24)
        root.addWidget(dock)

    def _reposition_table_overlays(self) -> None:
        w = self.table_container.width()
        h = self.table_container.height()
        if w <= 20 or h <= 20:
            return
        self.table_pill.adjustSize()
        self.table_pill.move(14, 12)

        self.tools_strip.adjustSize()
        self.tools_strip.move(max(14, w - self.tools_strip.width() - 14), 12)

        self.zoom_pill.adjustSize()
        self.zoom_pill.move(max(14, w - self.zoom_pill.width() - 14), max(48, h - self.zoom_pill.height() - 12))

        if self.elem_bar.isVisible():
            self.elem_bar.adjustSize()
            ex = max(14, int((w - self.elem_bar.width()) * 0.5))
            self.elem_bar.move(ex, max(48, h - self.elem_bar.height() - 12))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._reposition_table_overlays()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._reposition_table_overlays)

    def _setup_shortcuts(self) -> None:
        act_new = QAction(self)
        act_new.setShortcut(QKeySequence("Ctrl+N"))
        act_new.triggered.connect(self._on_new_project)
        self.addAction(act_new)

        act_open = QAction(self)
        act_open.setShortcut(QKeySequence("Ctrl+O"))
        act_open.triggered.connect(self._open_design_file_dialog)
        self.addAction(act_open)

    # -----------------------------------------------------------------
    # Language & Tab Switching
    # -----------------------------------------------------------------

    def _set_language(self, lang: str) -> None:
        if lang not in ("en", "es", "nl"):
            return
        self.lang = lang
        self.user_settings["language"] = lang
        save_user_settings(self.user_settings)
        self._retranslate()
        self._apply_snapshot_on_ui(self.session.get_state_snapshot())

    def _retranslate(self) -> None:
        self.setWindowTitle(tr(self.lang, "app_title"))
        for code, btn in self.lang_buttons.items():
            btn.setProperty("active", code == self.lang)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        self.btn_new.setText(tr(self.lang, "btn_new"))
        self.btn_new.setToolTip(tr(self.lang, "btn_new_tip"))
        self.btn_settings.setToolTip(tr(self.lang, "btn_settings"))
        self.btn_close.setToolTip(tr(self.lang, "btn_close_tip"))

        self.btn_scan.setText(tr(self.lang, "btn_scan"))
        self.btn_scan.setToolTip(tr(self.lang, "btn_scan_tip"))
        self.btn_rescan.setToolTip(tr(self.lang, "btn_rescan_tip"))
        self.btn_load.setText(tr(self.lang, "btn_load"))
        self.btn_load.setToolTip(tr(self.lang, "btn_load_tip"))
        self.btn_back.setText(tr(self.lang, "btn_back"))
        self.btn_next.setText(tr(self.lang, "btn_next"))
        self.btn_next.setToolTip(tr(self.lang, "btn_next_tip"))
        self.btn_project.setToolTip(tr(self.lang, "btn_project_tip"))
        self.btn_blank.setToolTip(tr(self.lang, "btn_blank_tip"))

        self.btn_snap.setToolTip(tr(self.lang, "btn_snap_tip"))
        self.btn_nest.setToolTip(tr(self.lang, "btn_auto_nest"))
        self.btn_undo.setToolTip(tr(self.lang, "elem_undo"))
        self.btn_elem_del.setText(tr(self.lang, "elem_delete"))

        self.parts_view.retranslate(self.lang)
        self.projector_view.retranslate(self.lang)
        self._update_tab_labels()
        self._update_hint_text()

    def _update_tab_labels(self, parts_count: int = 0) -> None:
        parts_txt = tr(self.lang, "tab_parts")
        if parts_count > 0:
            parts_txt = f"{parts_txt}  [{parts_count}]"
        labels = [
            tr(self.lang, "tab_split"),
            tr(self.lang, "tab_table"),
            tr(self.lang, "tab_projector"),
            parts_txt,
        ]
        for tb, txt in zip(self.tab_buttons, labels):
            tb.setText(txt)

    def _update_hint_text(self) -> None:
        if self._active_tab_idx == 3:
            self.hint_lbl.setText(tr(self.lang, "hint_parts"))
        elif self.elem_bar.isVisible():
            self.hint_lbl.setText(tr(self.lang, "hint_elem"))
        else:
            self.hint_lbl.setText(tr(self.lang, "hint_table"))

    def _switch_tab(self, idx: int) -> None:
        self._active_tab_idx = idx
        for i, tb in enumerate(self.tab_buttons):
            tb.setProperty("active", i == idx)
            tb.style().unpolish(tb)
            tb.style().polish(tb)

        if idx == 3:
            # Parts tab (LAST)
            self.stack.setCurrentIndex(1)
        else:
            self.stack.setCurrentIndex(0)
            if idx == 0:
                # Split (50 / 50)
                self.table_container.show()
                self.projector_view.show()
                half = max(320, self.width() // 2)
                self.split_view.setSizes([half, half])
            elif idx == 1:
                # Full Table
                self.table_container.show()
                self.projector_view.hide()
            elif idx == 2:
                # Full Projector
                self.table_container.hide()
                self.projector_view.show()
            QTimer.singleShot(0, self._reposition_table_overlays)
        self._update_hint_text()

    # -----------------------------------------------------------------
    # State Snapshot Rendering
    # -----------------------------------------------------------------

    def _apply_snapshot_on_ui(self, snap: dict[str, Any]) -> None:
        mode = snap.get("input_mode", "simulation")
        self.mode_pill.setText(tr(self.lang, "mode_live" if mode == "live" else "mode_sim"))
        self.mode_pill.setProperty("mode", mode)
        self.mode_pill.style().unpolish(self.mode_pill)
        self.mode_pill.style().polish(self.mode_pill)
        self.sample_links_wrap.setVisible(mode == "simulation")

        board = snap.get("board")
        design = snap.get("design")
        mosaic = snap.get("mosaic") or {}
        prog = mosaic.get("progressive") or {}
        parts = mosaic.get("parts") or {}
        parts_cnt = int(parts.get("total_count", 0))
        self._update_tab_labels(parts_cnt)

        # Header Board Size & Coverage Progress Bar
        if board:
            bdim = f"{board['length_mm']:.0f} × {board['width_mm']:.0f} mm"
            self.hdr_board_lbl.setText(f"·  {bdim}")
            self.table_pill_lbl.setText(f"TABLE · {board['length_mm']:.0f} × {board['width_mm']:.0f} MM")
            self.cap_board_dim.setText(bdim)
            self.cap_board_meta.setText(f"{board['angle_deg']:.1f}° · {board['thickness_mm']:.0f} mm")
        else:
            self.hdr_board_lbl.setText(f"·  {tr(self.lang, 'status_no_board')}")
            ws = snap.get("workspace") or {}
            self.table_pill_lbl.setText(
                f"TABLE · {ws.get('table_width_mm', 1780):.0f} × {ws.get('table_height_mm', 1040):.0f} MM"
            )
            self.cap_board_dim.setText(tr(self.lang, "status_no_board"))
            self.cap_board_meta.setText("")

        cov = float(prog.get("coverage_pct", 0.0)) if design else 0.0
        self.hdr_prog_bar.setValue(int(max(0.0, min(100.0, round(cov)))))
        self.hdr_prog_lbl.setText(f"{cov:.0f}%")

        # Conditional Physical Limits Guardrail Banner (ONLY appears on real warnings!)
        phys = snap.get("physical_limits") or {}
        warnings = phys.get("warnings") or []
        crit = [w for w in warnings if w["severity"] == "critical"]
        warn = [w for w in warnings if w["severity"] == "warn"]
        if crit:
            self.phys_banner.setProperty("severity", "critical")
            self.phys_lbl.setText(self._format_phys_warning(crit[0]))
            self.phys_lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #B42318;")
            self.phys_banner.show()
        elif warn:
            self.phys_banner.setProperty("severity", "warn")
            self.phys_lbl.setText(self._format_phys_warning(warn[0]))
            self.phys_lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #92400E;")
            self.phys_banner.show()
        else:
            self.phys_banner.hide()
        self.phys_banner.style().unpolish(self.phys_banner)
        self.phys_banner.style().polish(self.phys_banner)

        mm_px = phys.get("mm_per_px", [1.0, 1.0])
        self.phys_specs_lbl.setText(
            f"Table {phys.get('table_width_mm', 1780):.0f}×{phys.get('table_height_mm', 1040):.0f} · "
            f"{mm_px[0]:.2f} mm/px · Parallax {phys.get('max_parallax_shift_mm', 0.0):.1f} mm"
        )

        # Design & Progressive Counter Captions
        if design:
            sw = float(mosaic.get("scaled_width_mm", design["base_width_mm"]))
            sh = float(mosaic.get("scaled_height_mm", design["base_height_mm"]))
            self.cap_design_dim.setText(f"{sw:.0f} × {sh:.0f} mm")
            sc = float(mosaic.get("effective_scale", 1.0))
            self.scale_badge.setText("1:1" if abs(sc - 1.0) < 0.01 else f"{sc:.2f}×")
            self.scale_badge.show()
        else:
            self.cap_design_dim.setText(tr(self.lang, "status_no_design"))
            self.scale_badge.hide()

        active_num = int(prog.get("active_board_number", 1))
        done_cnt = int(prog.get("completed_count", 0))
        self.counter_num_lbl.setText(f"#{active_num}")
        self.counter_pct_lbl.setText(f"{cov:.0f}%")
        self.cap_done_lbl.setText(tr(self.lang, "done_count", n=done_cnt))

        jcuts = prog.get("joint_cut_lines") or []
        if jcuts:
            self.cap_cut_lbl.setText(f"CUT {len(jcuts)}× · {jcuts[0].get('length_mm', 0.0):.0f} mm")
        else:
            fids = prog.get("registration_markers") or []
            if fids:
                self.cap_cut_lbl.setText(" · ".join(str(f.get("label", "")) for f in fids[:3]))
            else:
                self.cap_cut_lbl.setText("")

        # Floating Element Transform Bar (exact match to elem_select_gizmo_es.png)
        sel_id = snap.get("selected_element_id")
        if sel_id:
            dim_txt = str(sel_id)
            for it in parts.get("items") or []:
                if it.get("elem_id") == sel_id:
                    dim_txt = f"{it['id']} · {it['length_mm']:.0f} × {it['width_mm']:.0f} mm"
                    break
            self.elem_lbl.setText(dim_txt)
            self.elem_bar.show()
        else:
            self.elem_bar.hide()

        # Floating Tool Icons State (Snap, Lock, Undo)
        snap_on = bool((snap.get("snap_config") or {}).get("enabled", True))
        self.btn_snap.setProperty("active", snap_on)
        self.btn_snap.setIcon(make_swiss_icon("snap", "#FFFFFF" if snap_on else "#111111"))
        self.btn_snap.style().unpolish(self.btn_snap)
        self.btn_snap.style().polish(self.btn_snap)

        locked = bool((snap.get("transform") or {}).get("locked_to_board", False))
        self.btn_lock.setProperty("active", locked)
        self.btn_lock.setIcon(make_swiss_icon("lock", "#FFFFFF" if locked else "#111111"))
        self.btn_lock.setToolTip(tr(self.lang, "btn_unlock" if locked else "btn_lock"))
        self.btn_lock.style().unpolish(self.btn_lock)
        self.btn_lock.style().polish(self.btn_lock)

        self.btn_undo.setEnabled(bool(snap.get("can_undo_design", False)))
        self.btn_elem_undo.setEnabled(bool(snap.get("can_undo_design", False)))
        self.btn_back.setEnabled(done_cnt > 0)
        self.btn_next.setEnabled(design is not None)
        self.btn_nest.setEnabled(design is not None and not locked)
        self.btn_rot90.setEnabled(design is not None and not locked)

        # Giant Send / Live Button State
        blanked = bool((snap.get("projector_display") or {}).get("blanked", True))
        self.btn_project.setText(tr(self.lang, "btn_project" if blanked else "btn_project_stop"))
        self.btn_project.setProperty("role", "dock_send" if blanked else "dock_send_live")
        self.btn_project.style().unpolish(self.btn_project)
        self.btn_project.style().polish(self.btn_project)

        # Update child views
        raster_bytes = self.session.design.raster_png_bytes if self.session.design else None
        self.canvas.set_snapshot(snap, raster_bytes=raster_bytes)
        self.parts_view.set_snapshot(snap)
        self.projector_view.set_snapshot(snap)
        self._reposition_table_overlays()
        self._update_hint_text()

    def _format_phys_warning(self, w: dict[str, Any]) -> str:
        code_map = {
            "aruco_occluded": "phys_warn_aruco",
            "out_of_table": "phys_warn_table",
            "out_of_fov": "phys_warn_fov",
            "high_parallax": "phys_warn_parallax",
            "single_aspect_risk": "phys_warn_aspect",
            "projector_uncalibrated": "phys_warn_uncal",
            "sync_disabled_interference": "phys_warn_sync",
        }
        key = code_map.get(w["code"], "phys_ok")
        return tr(self.lang, key, **(w.get("params") or {}))

    # -----------------------------------------------------------------
    # User Actions
    # -----------------------------------------------------------------

    def _on_cursor_moved(self, wx: float, wy: float) -> None:
        self.coord_lbl.setText(f"X {wx:.1f} · Y {wy:.1f} mm")

    def _on_zoom_changed(self, z: float) -> None:
        self.zoom_lbl.setText(f"{int(round(z * 100.0))}%")

    def _on_new_project(self) -> None:
        if self.session.design is not None:
            reply = QMessageBox.question(
                self,
                tr(self.lang, "confirm_new_title"),
                tr(self.lang, "confirm_new_body"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        self.session.new_project(keep_current_board=True)
        self.canvas.reset_view()
        self._switch_tab(0)

    def _on_scan_clicked(self) -> None:
        if self.session.input_mode == "simulation":
            sim_boards = [
                "board_1200x800",
                "board_1100x800_tilted",
                "board_1500x560_plank",
                "board_950x750_short",
            ]
            self._sim_board_cycle_idx = (self._sim_board_cycle_idx + 1) % len(sim_boards)
            self.session.load_simulation_board(sim_boards[self._sim_board_cycle_idx])
        else:
            self.session.rescan_moved_board(auto_project=False)

    def _on_send_clicked(self) -> None:
        blanked = bool((self.session.projector_display or {}).get("blanked", True))
        self.session.toggle_projection(blanked=not blanked)

    def _load_sim_sample(self, key: str) -> None:
        if self.session.input_mode != "simulation":
            return
        try:
            self.session.load_simulation_design(key)
            if key == "assembly_frame_dxf":
                self._switch_tab(3)
        except Exception as exc:
            QMessageBox.warning(self, "Sample Load Error", str(exc))

    def _open_design_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr(self.lang, "btn_load_tip"),
            "",
            "CAD, Blueprint & Board Files (*.dxf *.pdf *.png *.jpg *.jpeg *.bmp *.webp *.json);;All Files (*.*)",
        )
        if path:
            self._load_file_from_path(path)

    def _load_file_from_path(self, path_str: str) -> None:
        p = Path(path_str)
        if not p.is_file():
            return
        try:
            raw = p.read_bytes()
            if p.suffix.lower() == ".json":
                self.session.load_board_json_bytes(raw, p.name)
                return
            snap = self.session.load_design_bytes(raw, p.name)
            design = snap.get("design") or {}
            if design.get("needs_scale_prompt"):
                dlg = ScalePromptDialog(design, lang=self.lang, parent=self)
                if dlg.exec() == QDialog.DialogCode.Accepted:
                    if dlg.result_mode == "1to1":
                        self.session.update_transform(scale=1.0, confirm_scale=True)
                    elif dlg.result_target_w is not None:
                        self.session.update_transform(target_width_mm=dlg.result_target_w, confirm_scale=True)
                    else:
                        self.session.update_transform(scale=dlg.result_scale, confirm_scale=True)
        except Exception as exc:
            QMessageBox.critical(self, "Import Error", str(exc))

    def _on_rescan_clicked(self) -> None:
        if self.session.input_mode == "simulation":
            self.session.rescan_moved_board(dx_mm=0.0, dy_mm=0.0, d_angle_deg=0.0, auto_project=True)
        else:
            self.session.rescan_moved_board(auto_project=True)

    def _toggle_lock(self) -> None:
        self.session.update_transform(locked_to_board=not self.session.transform.locked_to_board)

    def _rotate_design_90(self) -> None:
        cur = float(self.session.transform.rotation_deg)
        self.session.update_transform(rotation_deg=(cur + 90.0) % 360.0)

    def _toggle_snap_enabled(self) -> None:
        cur = bool(self.session.snap_config.get("enabled", True))
        self.session.update_snap_config({"enabled": not cur})
        self.user_settings["snap_enabled"] = not cur
        save_user_settings(self.user_settings)

    def _quick_transform_selected(self, rot: float = 0.0, scale: float = 1.0) -> None:
        sel = self.session.selected_element_id
        if sel:
            self.session.edit_design_element(
                elem_id=sel,
                action="transform",
                delta_rotation_deg=rot,
                scale_factor=scale,
            )

    def _delete_selected_element(self) -> None:
        if self.session.selected_element_id:
            self._delete_element_by_id(self.session.selected_element_id)

    def _delete_element_by_id(self, elem_id: str) -> None:
        self.session.edit_design_element(elem_id=elem_id, action="delete")

    def _undo_design_edit(self) -> None:
        self.session.undo_design_edit()

    def _select_part_on_table(self, elem_id: str) -> None:
        self.session.set_selected_element(elem_id)

    def _export_parts_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, tr(self.lang, "parts_export_csv"), "ewoodx_parts.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            Path(path).write_bytes(self.session.build_parts_csv())
        except Exception as exc:
            QMessageBox.critical(self, "Export Error", str(exc))

    # -----------------------------------------------------------------
    # Two-Tier Settings -> Nested Camera & Projector Master Settings
    # -----------------------------------------------------------------

    def _open_settings(self) -> None:
        dlg = OperatorSettingsDialog(self.session, lang=self.lang, parent=self)
        dlg.overlays_changed.connect(self._on_overlays_changed)
        dlg.open_master_requested.connect(lambda: self._open_master_settings(parent_dialog=dlg))
        dlg.exec()

    def _on_overlays_changed(self, aruco: bool, fov: bool, parallax: bool) -> None:
        self._show_aruco = aruco
        self._show_fov = fov
        self._show_parallax = parallax
        self.canvas.set_overlay_flags(aruco, fov, parallax)

    def _open_master_settings(self, parent_dialog: QWidget | None = None) -> None:
        dlg = MasterSettingsDialog(
            session=self.session,
            process_manager=self.process_manager,
            log_history=self._log_history,
            lang=self.lang,
            parent=parent_dialog or self,
        )
        dlg.process_action_requested.connect(self.handle_process_action)
        dlg.exec()

    # -----------------------------------------------------------------
    # Graceful Close
    # -----------------------------------------------------------------

    def _request_app_close(self) -> None:
        self.close()

    def closeEvent(self, event) -> None:
        if self.closing:
            event.accept()
            return

        self.closing = True
        self.projector_view.close_popout()
        self.session.shutdown()

        if self.process_manager.has_active_processes:
            event.ignore()
            self.process_manager.stop_all()
            QTimer.singleShot(5500, self._force_close)
            return

        event.accept()

    def _on_all_processes_stopped(self) -> None:
        if self.closing:
            self.close()

    def _force_close(self) -> None:
        self.process_manager.kill_all()
        self.close()
