"""
Master Hardware & Calibration Settings Dialog (Level 2 — Nested inside Settings).

Exposes Prottay's complete eWoodX hardware configuration and process controls:
  - Tab 1: Camera & Sensing (Angetube 4K, Arducam, table & ArUco dims, tuning/calibration)
  - Tab 2: Projector & Calibration (3D mounting parallax coords, resolution, monitor origin,
           fine offsets, manual/auto calibration launchers)
  - Tab 3: Real-Time Stream, CaptureSync Blanking & Prottay ProcessManager controls + logs
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from projects.ewoodx.operations.design.settings_store import (
    apply_master_hardware_config,
    read_master_hardware_config,
)
from projects.ewoodx.operations.design_composer import EWoodXDesignComposer as WXDesignSession
from projects.ewoodx.app.i18n import tr
from projects.ewoodx.app.process_manager import ProcessManager


class MasterSettingsDialog(QDialog):
    """Tucked-away technical settings dialog for Camera, Projector, Sync, and Processes."""

    hardware_config_applied = Signal()
    process_action_requested = Signal(str, str)  # (process_id, "start" | "stop")

    def __init__(
        self,
        session: WXDesignSession,
        process_manager: ProcessManager,
        log_history: list[str],
        lang: str = "en",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.session = session
        self.process_manager = process_manager
        self.lang = lang
        self.hw = read_master_hardware_config()

        self.setWindowTitle(tr(lang, "master_title"))
        self.resize(860, 680)
        self.setModal(True)

        self._proc_status_labels: dict[str, QLabel] = {}
        self._build_ui(log_history)
        self._bind_process_signals()

    def _build_ui(self, log_history: list[str]) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        hdr = QLabel(tr(self.lang, "master_title"))
        hdr.setStyleSheet("font-size: 16px; font-weight: 700;")
        sub = QLabel(
            "Direct interface to projects/ewoodx/config/{sensing,projection,communication,synchronization}.py "
            "and Prottay's managed hardware processes."
        )
        sub.setStyleSheet("color: #707070; font-size: 12px;")
        root.addWidget(hdr)
        root.addWidget(sub)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_camera_tab(), tr(self.lang, "master_tab_camera").replace("&", "&&"))
        self.tabs.addTab(self._build_projector_tab(), tr(self.lang, "master_tab_projector").replace("&", "&&"))
        self.tabs.addTab(self._build_stream_tab(log_history), tr(self.lang, "master_tab_stream").replace("&", "&&"))
        root.addWidget(self.tabs, stretch=1)

        # Footer buttons
        foot = QHBoxLayout()
        self.status_msg = QLabel("")
        self.status_msg.setStyleSheet("color: #1F7A4C; font-weight: 600;")
        foot.addWidget(self.status_msg, stretch=1)

        btn_session = QPushButton(tr(self.lang, "master_apply_mem"))
        btn_session.clicked.connect(lambda: self._apply_changes(persist=False))
        btn_save = QPushButton(tr(self.lang, "master_save_apply"))
        btn_save.setProperty("role", "primary")
        btn_save.clicked.connect(lambda: self._apply_changes(persist=True))
        btn_close = QPushButton(tr(self.lang, "btn_close"))
        btn_close.clicked.connect(self.accept)

        foot.addWidget(btn_session)
        foot.addWidget(btn_save)
        foot.addWidget(btn_close)
        root.addLayout(foot)

    # -----------------------------------------------------------------
    # Tab 1: Camera & Sensing
    # -----------------------------------------------------------------

    def _build_camera_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setSpacing(10)

        s = self.hw["sensing"]
        cal = self.hw["calibration_status"]

        # Workspace & Segmentation
        grp_ws = QGroupBox("Physical Workspace Table && Segmentation")
        g_ws = QGridLayout(grp_ws)

        self.spin_table_w = QDoubleSpinBox()
        self.spin_table_w.setRange(400.0, 5000.0)
        self.spin_table_w.setValue(s["TABLE_WIDTH_MM"])
        self.spin_table_w.setSuffix(" mm")

        self.spin_table_h = QDoubleSpinBox()
        self.spin_table_h.setRange(300.0, 4000.0)
        self.spin_table_h.setValue(s["TABLE_HEIGHT_MM"])
        self.spin_table_h.setSuffix(" mm")

        self.combo_equip = QComboBox()
        self.combo_equip.addItem("Angetube 4K Webcam (fisheye)", "webcam")
        self.combo_equip.addItem("Arducam (1280×720)", "arducam")
        self.combo_equip.setCurrentIndex(0 if self.session.equipment == "webcam" else 1)

        self.combo_seg = QComboBox()
        self.combo_seg.addItem("Multi-Timber (square boards + holes)", "multi")
        self.combo_seg.addItem("Single-Timber (requires aspect ratio >= 1.8)", "single")
        self.combo_seg.setCurrentIndex(0 if self.session.segmentation_mode == "multi" else 1)

        self.spin_min_area = QSpinBox()
        self.spin_min_area.setRange(500, 100000)
        self.spin_min_area.setValue(s["MULTI_TIMBER_MIN_CONTOUR_AREA_PX"])

        self.spin_def_thick = QDoubleSpinBox()
        self.spin_def_thick.setRange(0.0, 200.0)
        self.spin_def_thick.setValue(s["TIMBER_THICKNESS_MM"])
        self.spin_def_thick.setSuffix(" mm")

        g_ws.addWidget(QLabel("Table Width (M1→M0):"), 0, 0)
        g_ws.addWidget(self.spin_table_w, 0, 1)
        g_ws.addWidget(QLabel("Table Height (M1→M2):"), 0, 2)
        g_ws.addWidget(self.spin_table_h, 0, 3)
        g_ws.addWidget(QLabel("Active Camera:"), 1, 0)
        g_ws.addWidget(self.combo_equip, 1, 1)
        g_ws.addWidget(QLabel("Segmentation Mode:"), 1, 2)
        g_ws.addWidget(self.combo_seg, 1, 3)
        g_ws.addWidget(QLabel("Min Contour Area (px):"), 2, 0)
        g_ws.addWidget(self.spin_min_area, 2, 1)
        g_ws.addWidget(QLabel("Default Thickness:"), 2, 2)
        g_ws.addWidget(self.spin_def_thick, 2, 3)
        lay.addWidget(grp_ws)

        # Angetube 4K Parameters
        grp_ang = QGroupBox("Angetube 4K Camera Parameters (config/sensing.py)")
        g_ang = QGridLayout(grp_ang)

        self.spin_ang_idx = QSpinBox()
        self.spin_ang_idx.setRange(0, 16)
        self.spin_ang_idx.setValue(s["ANGETUBE_CAMERA_INDEX"])

        self.spin_ang_h = QDoubleSpinBox()
        self.spin_ang_h.setRange(500.0, 5000.0)
        self.spin_ang_h.setValue(s["ANGETUBE_CAMERA_HEIGHT_MM"])
        self.spin_ang_h.setSuffix(" mm")

        self.spin_ang_marker = QDoubleSpinBox()
        self.spin_ang_marker.setRange(30.0, 400.0)
        self.spin_ang_marker.setValue(s["ANGETUBE_MARKER_SIZE_MM"])
        self.spin_ang_marker.setSuffix(" mm")

        self.spin_ang_zoom = QDoubleSpinBox()
        self.spin_ang_zoom.setRange(1.0, 4.0)
        self.spin_ang_zoom.setSingleStep(0.1)
        self.spin_ang_zoom.setValue(s["ANGETUBE_DIGITAL_ZOOM"])

        self.spin_ang_focus = QSpinBox()
        self.spin_ang_focus.setRange(0, 1023)
        self.spin_ang_focus.setValue(s["ANGETUBE_FOCUS_VALUE"])

        self.spin_ang_bright = QSpinBox()
        self.spin_ang_bright.setRange(0, 100)
        self.spin_ang_bright.setValue(s["ANGETUBE_BRIGHTNESS"])

        self.spin_ang_contrast = QSpinBox()
        self.spin_ang_contrast.setRange(0, 100)
        self.spin_ang_contrast.setValue(s["ANGETUBE_CONTRAST"])

        self.spin_ard_h = QDoubleSpinBox()
        self.spin_ard_h.setRange(500.0, 5000.0)
        self.spin_ard_h.setValue(s["ARDUCAM_CAMERA_HEIGHT_MM"])
        self.spin_ard_h.setSuffix(" mm")

        g_ang.addWidget(QLabel("Camera Index:"), 0, 0)
        g_ang.addWidget(self.spin_ang_idx, 0, 1)
        g_ang.addWidget(QLabel("Camera Height Z:"), 0, 2)
        g_ang.addWidget(self.spin_ang_h, 0, 3)
        g_ang.addWidget(QLabel("ArUco Marker Size:"), 1, 0)
        g_ang.addWidget(self.spin_ang_marker, 1, 1)
        g_ang.addWidget(QLabel("Digital Zoom:"), 1, 2)
        g_ang.addWidget(self.spin_ang_zoom, 1, 3)
        g_ang.addWidget(QLabel("Manual Focus:"), 2, 0)
        g_ang.addWidget(self.spin_ang_focus, 2, 1)
        g_ang.addWidget(QLabel("Brightness / Contrast:"), 2, 2)
        bc_box = QHBoxLayout()
        bc_box.addWidget(self.spin_ang_bright)
        bc_box.addWidget(self.spin_ang_contrast)
        g_ang.addLayout(bc_box, 2, 3)
        g_ang.addWidget(QLabel("Arducam Height Z:"), 3, 0)
        g_ang.addWidget(self.spin_ard_h, 3, 1)
        lay.addWidget(grp_ang)

        # Calibration Status & Launchers
        grp_cal = QGroupBox("Camera Calibration Status && Prottay Calibration Tools")
        v_cal = QVBoxLayout(grp_cal)
        status_line = QLabel(
            f"Angetube Intrinsic: {'READY' if cal['angetube_intrinsic'] else 'MISSING'}   ·   "
            f"Angetube Extrinsic: {'READY' if cal['angetube_extrinsic'] else 'MISSING'}   ·   "
            f"Arducam Intrinsic: {'READY' if cal['arducam_intrinsic'] else 'MISSING'}   ·   "
            f"Arducam Extrinsic: {'READY' if cal['arducam_extrinsic'] else 'MISSING'}"
        )
        status_line.setStyleSheet("font-weight: 600;")
        v_cal.addWidget(status_line)

        btn_row = QHBoxLayout()
        b_tune = QPushButton("Launch Angetube Camera Tuning")
        b_tune.clicked.connect(lambda: self.process_action_requested.emit("tune_camera", "start"))
        b_extr = QPushButton("Calibrate Angetube Extrinsic (ArUco)")
        b_extr.clicked.connect(lambda: self.process_action_requested.emit("cal_cam_extrinsic", "start"))
        b_intr = QPushButton("Calibrate Angetube Intrinsic (Checkerboard)")
        b_intr.clicked.connect(lambda: self.process_action_requested.emit("cal_cam_intrinsic", "start"))
        btn_row.addWidget(b_tune)
        btn_row.addWidget(b_extr)
        btn_row.addWidget(b_intr)
        v_cal.addLayout(btn_row)
        lay.addWidget(grp_cal)
        lay.addStretch()

        scroll.setWidget(inner)
        return scroll

    # -----------------------------------------------------------------
    # Tab 2: Projector & Calibration
    # -----------------------------------------------------------------

    def _build_projector_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setSpacing(10)

        p = self.hw["projection"]
        cal = self.hw["calibration_status"]

        # Physical 3D Mounting (Parallax Origin)
        grp_3d = QGroupBox("Ceiling Projector 3D Physical Coordinates (Parallax Model)")
        g3 = QGridLayout(grp_3d)

        self.spin_proj_z = QDoubleSpinBox()
        self.spin_proj_z.setRange(500.0, 6000.0)
        self.spin_proj_z.setValue(p["PROJECTOR_HEIGHT_MM"])
        self.spin_proj_z.setSuffix(" mm")

        self.spin_proj_x = QDoubleSpinBox()
        self.spin_proj_x.setRange(-2000.0, 5000.0)
        self.spin_proj_x.setValue(p["PROJECTOR_POS_X_MM"])
        self.spin_proj_x.setSuffix(" mm")

        self.spin_proj_y = QDoubleSpinBox()
        self.spin_proj_y.setRange(-2000.0, 5000.0)
        self.spin_proj_y.setValue(p["PROJECTOR_POS_Y_MM"])
        self.spin_proj_y.setSuffix(" mm")

        self.spin_off_x = QDoubleSpinBox()
        self.spin_off_x.setRange(-200.0, 200.0)
        self.spin_off_x.setSingleStep(0.5)
        self.spin_off_x.setValue(p["PROJECTOR_OFFSET_X_MM"])
        self.spin_off_x.setSuffix(" mm")

        self.spin_off_y = QDoubleSpinBox()
        self.spin_off_y.setRange(-200.0, 200.0)
        self.spin_off_y.setSingleStep(0.5)
        self.spin_off_y.setValue(p["PROJECTOR_OFFSET_Y_MM"])
        self.spin_off_y.setSuffix(" mm")

        g3.addWidget(QLabel("Height Z above table:"), 0, 0)
        g3.addWidget(self.spin_proj_z, 0, 1)
        g3.addWidget(QLabel("Mount X (world mm):"), 0, 2)
        g3.addWidget(self.spin_proj_x, 0, 3)
        g3.addWidget(QLabel("Mount Y (world mm):"), 1, 0)
        g3.addWidget(self.spin_proj_y, 1, 1)
        g3.addWidget(QLabel("Fine Offset X / Y:"), 1, 2)
        off_row = QHBoxLayout()
        off_row.addWidget(self.spin_off_x)
        off_row.addWidget(self.spin_off_y)
        g3.addLayout(off_row, 1, 3)

        note_3d = QLabel(
            "Parallax formula (ProjectorGeometry): P' = C + (P - C) * H / (H - thickness). "
            "At (920, 50, 2300 mm), a 40 mm board at Y=1040 mm shifts by +17.5 mm."
        )
        note_3d.setWordWrap(True)
        note_3d.setStyleSheet("color: #707070; font-size: 11px;")
        g3.addWidget(note_3d, 2, 0, 1, 4)
        lay.addWidget(grp_3d)

        # Display & Monitor Origin
        grp_disp = QGroupBox("Projector Display Output && Extended Monitor Position")
        gd = QGridLayout(grp_disp)

        self.spin_pw = QSpinBox()
        self.spin_pw.setRange(640, 4096)
        self.spin_pw.setValue(p["PROJECTOR_WIDTH"])

        self.spin_ph = QSpinBox()
        self.spin_ph.setRange(480, 2160)
        self.spin_ph.setValue(p["PROJECTOR_HEIGHT"])

        self.spin_ox = QSpinBox()
        self.spin_ox.setRange(-7680, 7680)
        self.spin_ox.setValue(p["PROJECTOR_SCREEN_ORIGIN_X"])

        self.spin_oy = QSpinBox()
        self.spin_oy.setRange(-4320, 4320)
        self.spin_oy.setValue(p["PROJECTOR_SCREEN_ORIGIN_Y"])

        self.combo_cal_mode = QComboBox()
        self.combo_cal_mode.addItem("Manual (4-Corner Crosshair Homography)", "manual")
        self.combo_cal_mode.addItem("Automatic (Camera-Projector 20-Dot Loop)", "automatic")
        self.combo_cal_mode.setCurrentIndex(0 if p["PROJECTOR_CALIBRATION_MODE"] == "manual" else 1)

        gd.addWidget(QLabel("Resolution Width (px):"), 0, 0)
        gd.addWidget(self.spin_pw, 0, 1)
        gd.addWidget(QLabel("Resolution Height (px):"), 0, 2)
        gd.addWidget(self.spin_ph, 0, 3)
        gd.addWidget(QLabel("Monitor 2 Origin X:"), 1, 0)
        gd.addWidget(self.spin_ox, 1, 1)
        gd.addWidget(QLabel("Monitor 2 Origin Y:"), 1, 2)
        gd.addWidget(self.spin_oy, 1, 3)
        gd.addWidget(QLabel("Active Calibration Mode:"), 2, 0)
        gd.addWidget(self.combo_cal_mode, 2, 1, 1, 3)
        lay.addWidget(grp_disp)

        # Calibration Launchers
        grp_pcal = QGroupBox("Projector Homography Calibration")
        vp = QVBoxLayout(grp_pcal)
        pstat = QLabel(
            f"Manual NPZ: {'CALIBRATED' if cal['projector_manual'] else 'NOT FOUND'}   ·   "
            f"Automatic NPZ: {'CALIBRATED' if cal['projector_automatic'] else 'NOT FOUND'}\n"
            f"Active file: {cal['active_projector_file']}"
        )
        pstat.setWordWrap(True)
        pstat.setStyleSheet("font-weight: 600;")
        vp.addWidget(pstat)

        row_pc = QHBoxLayout()
        b_man = QPushButton("Run 4-Corner Manual Calibration")
        b_man.setProperty("role", "primary")
        b_man.clicked.connect(lambda: self.process_action_requested.emit("cal_proj_manual", "start"))
        b_auto = QPushButton("Run Automatic Camera-Projector Calibration")
        b_auto.clicked.connect(lambda: self.process_action_requested.emit("cal_proj_auto", "start"))
        row_pc.addWidget(b_man)
        row_pc.addWidget(b_auto)
        vp.addLayout(row_pc)
        lay.addWidget(grp_pcal)
        lay.addStretch()

        scroll.setWidget(inner)
        return scroll

    # -----------------------------------------------------------------
    # Tab 3: Real-Time Stream, CaptureSync & Prottay ProcessManager
    # -----------------------------------------------------------------

    def _build_stream_tab(self, log_history: list[str]) -> QWidget:
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setSpacing(10)

        c = self.hw["communication"]
        sy = self.hw["synchronization"]

        # Network & CaptureSync Blanking
        top_row = QHBoxLayout()

        grp_net = QGroupBox("EWoodXStreamHost TCP Ports")
        fn = QFormLayout(grp_net)
        self.edit_host = QLineEdit(c["STREAM_HOST"])
        self.spin_p_sense = QSpinBox()
        self.spin_p_sense.setRange(1024, 65535)
        self.spin_p_sense.setValue(c["SENSING_STREAM_PORT"])
        self.spin_p_proj = QSpinBox()
        self.spin_p_proj.setRange(1024, 65535)
        self.spin_p_proj.setValue(c["PROJECTOR_STREAM_PORT"])
        self.spin_p_ctrl = QSpinBox()
        self.spin_p_ctrl.setRange(1024, 65535)
        self.spin_p_ctrl.setValue(c["CONTROLLER_STREAM_PORT"])
        fn.addRow("Stream Host IP:", self.edit_host)
        fn.addRow("Sensing Port:", self.spin_p_sense)
        fn.addRow("Projector Port:", self.spin_p_proj)
        fn.addRow("Controller Port:", self.spin_p_ctrl)
        top_row.addWidget(grp_net)

        grp_sync = QGroupBox("CaptureSync (Projector Blanking During Camera Capture)")
        fs = QFormLayout(grp_sync)
        self.chk_sync = QCheckBox("Enable Projector Blanking Sync (prevents light interference)")
        self.chk_sync.setChecked(bool(sy["ENABLE_SYNCHRONIZATION"]))
        self.spin_settle = QSpinBox()
        self.spin_settle.setRange(10, 1000)
        self.spin_settle.setValue(sy["SYNC_SETTLING_TIME_MS"])
        self.spin_settle.setSuffix(" ms")
        self.spin_discard = QSpinBox()
        self.spin_discard.setRange(0, 10)
        self.spin_discard.setValue(sy["SYNC_DISCARD_FRAMES"])
        self.spin_min_vis = QSpinBox()
        self.spin_min_vis.setRange(50, 2000)
        self.spin_min_vis.setValue(sy["SYNC_MIN_PROJECTION_TIME_MS"])
        self.spin_min_vis.setSuffix(" ms")
        fs.addRow(self.chk_sync)
        fs.addRow("Settling Time:", self.spin_settle)
        fs.addRow("Discard Buffered Frames:", self.spin_discard)
        fs.addRow("Min Projection Visibility:", self.spin_min_vis)
        top_row.addWidget(grp_sync)

        lay.addLayout(top_row)

        # Managed Prottay Processes
        grp_proc = QGroupBox("Prottay Hardware Runtime Processes (ProcessManager)")
        gp = QGridLayout(grp_proc)
        rows = [
            ("stream_host", "1. Central Stream Host (6201/6202/6203)"),
            ("sensing_stream", "2. Live Camera Sensing Stream"),
            ("projector_stream", "3. Ceiling Projector Stream (Monitor 2)"),
        ]
        for idx, (pid, label) in enumerate(rows):
            gp.addWidget(QLabel(label), idx, 0)
            b_start = QPushButton("Start")
            b_stop = QPushButton("Stop")
            b_start.clicked.connect(lambda _=False, p_id=pid: self.process_action_requested.emit(p_id, "start"))
            b_stop.clicked.connect(lambda _=False, p_id=pid: self.process_action_requested.emit(p_id, "stop"))
            st = QLabel(self._current_proc_state(pid))
            st.setMinimumWidth(90)
            self._proc_status_labels[pid] = st
            gp.addWidget(b_start, idx, 1)
            gp.addWidget(b_stop, idx, 2)
            gp.addWidget(st, idx, 3)

        # Connect WX controller client to Stream Host
        b_conn = QPushButton("Connect WX Client to Stream Host")
        b_conn.setProperty("role", "primary")
        b_conn.clicked.connect(self._connect_wx_client)
        b_disc = QPushButton("Disconnect WX Client")
        b_disc.clicked.connect(self._disconnect_wx_client)
        self.lbl_wx_conn = QLabel(
            "Connected" if self.session.stream_bridge.connected else "Disconnected"
        )
        gp.addWidget(QLabel("4. WX Design Controller Client"), 3, 0)
        gp.addWidget(b_conn, 3, 1)
        gp.addWidget(b_disc, 3, 2)
        gp.addWidget(self.lbl_wx_conn, 3, 3)
        lay.addWidget(grp_proc)

        # Process log console
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(150)
        self.log_view.setPlainText("\n".join(log_history[-300:]))
        lay.addWidget(self.log_view, stretch=1)
        return inner

    def _current_proc_state(self, pid: str) -> str:
        try:
            proc = self.process_manager.get(pid)
            return "Running" if proc.is_running else ("Starting" if proc.is_active else "Stopped")
        except KeyError:
            return "Stopped"

    def _bind_process_signals(self) -> None:
        self.process_manager.state_changed.connect(self._on_proc_state)
        self.process_manager.output_received.connect(self._on_proc_output)

    def _on_proc_state(self, process_id: str, state: str) -> None:
        lbl = self._proc_status_labels.get(process_id)
        if lbl is not None:
            lbl.setText(state)

    def _on_proc_output(self, process_id: str, output: str) -> None:
        for line in output.splitlines():
            if line.strip():
                self.log_view.appendPlainText(f"[{process_id.upper()}] {line}")

    def _connect_wx_client(self) -> None:
        res = self.session.stream_bridge.connect(
            host=self.edit_host.text().strip() or "127.0.0.1",
            port=int(self.spin_p_ctrl.value()),
        )
        if res["connected"]:
            self.lbl_wx_conn.setText("Connected")
            self.status_msg.setText("WX connected to EWoodXStreamHost.")
        else:
            self.lbl_wx_conn.setText("Unavailable")
            QMessageBox.warning(
                self,
                "Stream Host Unavailable",
                f"Could not connect to {res['host']}:{res['port']}.\n{res.get('last_error', '')}\n\n"
                "Start '1. Central Stream Host' first.",
            )

    def _disconnect_wx_client(self) -> None:
        self.session.stream_bridge.disconnect()
        self.lbl_wx_conn.setText("Disconnected")

    def _apply_changes(self, persist: bool) -> None:
        updates = {
            "sensing": {
                "TABLE_WIDTH_MM": float(self.spin_table_w.value()),
                "TABLE_HEIGHT_MM": float(self.spin_table_h.value()),
                "ANGETUBE_CAMERA_INDEX": int(self.spin_ang_idx.value()),
                "ANGETUBE_CAMERA_HEIGHT_MM": float(self.spin_ang_h.value()),
                "ANGETUBE_MARKER_SIZE_MM": float(self.spin_ang_marker.value()),
                "ANGETUBE_DIGITAL_ZOOM": float(self.spin_ang_zoom.value()),
                "ANGETUBE_FOCUS_VALUE": int(self.spin_ang_focus.value()),
                "ANGETUBE_BRIGHTNESS": int(self.spin_ang_bright.value()),
                "ANGETUBE_CONTRAST": int(self.spin_ang_contrast.value()),
                "ARDUCAM_CAMERA_HEIGHT_MM": float(self.spin_ard_h.value()),
                "MULTI_TIMBER_MIN_CONTOUR_AREA_PX": int(self.spin_min_area.value()),
                "TIMBER_THICKNESS_MM": float(self.spin_def_thick.value()),
            },
            "projection": {
                "PROJECTOR_HEIGHT_MM": float(self.spin_proj_z.value()),
                "PROJECTOR_POS_X_MM": float(self.spin_proj_x.value()),
                "PROJECTOR_POS_Y_MM": float(self.spin_proj_y.value()),
                "PROJECTOR_OFFSET_X_MM": float(self.spin_off_x.value()),
                "PROJECTOR_OFFSET_Y_MM": float(self.spin_off_y.value()),
                "PROJECTOR_WIDTH": int(self.spin_pw.value()),
                "PROJECTOR_HEIGHT": int(self.spin_ph.value()),
                "PROJECTOR_SCREEN_ORIGIN_X": int(self.spin_ox.value()),
                "PROJECTOR_SCREEN_ORIGIN_Y": int(self.spin_oy.value()),
                "PROJECTOR_CALIBRATION_MODE": str(self.combo_cal_mode.currentData()),
            },
            "communication": {
                "STREAM_HOST": self.edit_host.text().strip() or "127.0.0.1",
                "SENSING_STREAM_PORT": int(self.spin_p_sense.value()),
                "PROJECTOR_STREAM_PORT": int(self.spin_p_proj.value()),
                "CONTROLLER_STREAM_PORT": int(self.spin_p_ctrl.value()),
            },
            "synchronization": {
                "ENABLE_SYNCHRONIZATION": bool(self.chk_sync.isChecked()),
                "SYNC_SETTLING_TIME_MS": int(self.spin_settle.value()),
                "SYNC_DISCARD_FRAMES": int(self.spin_discard.value()),
                "SYNC_MIN_PROJECTION_TIME_MS": int(self.spin_min_vis.value()),
            },
        }
        apply_master_hardware_config(updates, persist_to_files=persist)
        self.session.update_operator_preferences(
            {
                "sensing_equipment": str(self.combo_equip.currentData()),
                "segmentation_mode": str(self.combo_seg.currentData()),
            }
        )
        self.session.refresh_hardware_config()
        self.hardware_config_applied.emit()
        self.status_msg.setText(
            tr(self.lang, "master_saved_ok") if persist else "Applied to active session."
        )
