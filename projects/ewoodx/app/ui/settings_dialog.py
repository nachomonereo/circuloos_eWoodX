"""
Operator Settings Dialog (Level 1) with Tucked-Away Master Hardware Gate.

Everyday workshop controls live here:
  - Input Source switch: LIVE HARDWARE vs SIMULATION (disconnects fake inputs!)
  - Real-Time Stream policy (Real-Time Follow / Freeze-on-Cut / Manual Scan)
  - Board thickness (with 10/20/30/40 mm Prottay plate presets), rotation, scale
  - Physical Limits visual overlay toggles (ArUco keep-out, Projector FOV, Parallax)
  - Offline Simulation Sandbox (automatically hidden when in LIVE HARDWARE mode!)
  - Nested gate button at the bottom -> `Camera & Projector Settings ▸` (Master Settings)
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from projects.ewoodx.config import ALLOW_SIMULATION_MODE
from projects.ewoodx.operations.design_composer import EWoodXDesignComposer as WXDesignSession
from projects.ewoodx.app.i18n import tr


class OperatorSettingsDialog(QDialog):
    """Clean Swiss-style operator settings window with secondary Master Settings gate."""

    open_master_requested = Signal()
    overlays_changed = Signal(bool, bool, bool)

    def __init__(
        self,
        session: WXDesignSession,
        lang: str = "en",
        show_aruco: bool = True,
        show_fov: bool = True,
        show_parallax: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.session = session
        self.lang = lang
        self._show_aruco = show_aruco
        self._show_fov = show_fov
        self._show_parallax = show_parallax

        self.setWindowTitle(tr(lang, "settings_title"))
        self.resize(660, 790)
        self.setModal(True)

        self._build_ui()
        self._sync_from_session()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setSpacing(12)

        # -------------------------------------------------------------
        # 1. Input Source & Real-Time Stream (LIVE vs SIMULATION)
        # -------------------------------------------------------------
        grp_in = QGroupBox(tr(self.lang, "settings_input_group").replace("&", "&&"))
        fin = QFormLayout(grp_in)

        self.combo_mode = QComboBox()
        self.combo_mode.addItem(tr(self.lang, "mode_live"), "live")
        if ALLOW_SIMULATION_MODE:
            self.combo_mode.addItem(tr(self.lang, "mode_sim"), "simulation")
        self.combo_mode.currentIndexChanged.connect(self._on_mode_changed)

        self.lbl_mode_note = QLabel()
        self.lbl_mode_note.setWordWrap(True)
        self.lbl_mode_note.setStyleSheet("color: #707070; font-size: 11px;")

        self.combo_policy = QComboBox()
        self.combo_policy.addItem(tr(self.lang, "stream_realtime"), "realtime_follow")
        self.combo_policy.addItem(tr(self.lang, "stream_freeze"), "freeze_on_cut")
        self.combo_policy.addItem(tr(self.lang, "stream_manual"), "manual_scan")
        self.combo_policy.currentIndexChanged.connect(self._on_policy_changed)

        self.spin_deadband = QDoubleSpinBox()
        self.spin_deadband.setRange(0.0, 20.0)
        self.spin_deadband.setSingleStep(0.5)
        self.spin_deadband.setSuffix(" mm")
        self.spin_deadband.valueChanged.connect(
            lambda v: self.session.update_operator_preferences({"jitter_deadband_mm": float(v)})
        )

        row_rt = QHBoxLayout()
        b_load_json = QPushButton("Load Board JSON...")
        b_load_json.clicked.connect(self._load_board_json_file)
        b_load_rt = QPushButton("Read Latest Runtime JSON")
        b_load_rt.clicked.connect(self._load_runtime_json)
        row_rt.addWidget(b_load_json)
        row_rt.addWidget(b_load_rt)

        fin.addRow(tr(self.lang, "settings_input_mode") + ":", self.combo_mode)
        fin.addRow(self.lbl_mode_note)
        fin.addRow(tr(self.lang, "settings_stream_policy") + ":", self.combo_policy)
        fin.addRow(tr(self.lang, "settings_deadband") + ":", self.spin_deadband)
        fin.addRow(row_rt)
        lay.addWidget(grp_in)

        # -------------------------------------------------------------
        # 2. Design, Scale & Board Thickness
        # -------------------------------------------------------------
        grp_wf = QGroupBox(tr(self.lang, "settings_workflow_group").replace("&", "&&"))
        fwf = QFormLayout(grp_wf)

        self.combo_wf = QComboBox()
        self.combo_wf.addItem(tr(self.lang, "wf_cut"), "cut")
        self.combo_wf.addItem(tr(self.lang, "wf_assembly"), "assembly")
        self.combo_wf.currentIndexChanged.connect(
            lambda _: self.session.update_operator_preferences({"workflow": str(self.combo_wf.currentData())})
        )

        # Thickness + Prottay's 4 colored reference plates (10/20/30/40 mm)
        thick_row = QHBoxLayout()
        self.spin_thick = QDoubleSpinBox()
        self.spin_thick.setRange(0.0, 200.0)
        self.spin_thick.setSingleStep(1.0)
        self.spin_thick.setSuffix(" mm")
        self.spin_thick.editingFinished.connect(
            lambda: self.session.set_board_thickness(float(self.spin_thick.value()))
        )
        thick_row.addWidget(self.spin_thick, stretch=1)
        for plate_mm in (10, 20, 30, 40):
            pb = QPushButton(f"{plate_mm}")
            pb.setFixedWidth(44)
            pb.setToolTip(f"Prottay thickness plate: {plate_mm} mm")
            pb.clicked.connect(lambda _=False, t=float(plate_mm): self._set_plate_thickness(t))
            thick_row.addWidget(pb)

        self.spin_rot = QDoubleSpinBox()
        self.spin_rot.setRange(-360.0, 360.0)
        self.spin_rot.setSingleStep(1.0)
        self.spin_rot.setSuffix("°")
        self.spin_rot.editingFinished.connect(
            lambda: self.session.update_transform(rotation_deg=float(self.spin_rot.value()))
        )

        scale_row = QHBoxLayout()
        self.spin_scale = QDoubleSpinBox()
        self.spin_scale.setRange(0.05, 50.0)
        self.spin_scale.setSingleStep(0.1)
        self.spin_scale.setDecimals(3)
        self.btn_apply_scale = QPushButton(tr(self.lang, "scale_apply"))
        self.btn_apply_scale.clicked.connect(self._apply_scale)
        self.btn_vectorize = QPushButton("Vectorize Image")
        self.btn_vectorize.clicked.connect(self._vectorize_image)
        scale_row.addWidget(self.spin_scale)
        scale_row.addWidget(self.btn_apply_scale)
        scale_row.addWidget(self.btn_vectorize)

        fwf.addRow(tr(self.lang, "settings_workflow") + ":", self.combo_wf)
        fwf.addRow(tr(self.lang, "settings_thickness") + ":", thick_row)
        fwf.addRow(tr(self.lang, "settings_rotation") + ":", self.spin_rot)
        fwf.addRow(tr(self.lang, "settings_scale") + ":", scale_row)
        lay.addWidget(grp_wf)

        # -------------------------------------------------------------
        # 2b. Board Snap Configuration (Whole-Design Dragging)
        # -------------------------------------------------------------
        grp_snap = QGroupBox(tr(self.lang, "settings_snap_group").replace("&", "&&"))
        fsnap = QFormLayout(grp_snap)

        self.chk_snap_en = QCheckBox(tr(self.lang, "settings_snap_enable").replace("&", "&&"))
        self.chk_snap_edges = QCheckBox(tr(self.lang, "settings_snap_edges").replace("&", "&&"))
        self.chk_snap_center = QCheckBox(tr(self.lang, "settings_snap_center").replace("&", "&&"))
        self.chk_snap_prior = QCheckBox(tr(self.lang, "settings_snap_prior").replace("&", "&&"))
        self.chk_snap_angle = QCheckBox(tr(self.lang, "settings_snap_angle").replace("&", "&&"))

        self.spin_snap_rad = QDoubleSpinBox()
        self.spin_snap_rad.setRange(2.0, 60.0)
        self.spin_snap_rad.setSingleStep(2.0)
        self.spin_snap_rad.setSuffix(" mm")

        self.spin_snap_margin = QDoubleSpinBox()
        self.spin_snap_margin.setRange(0.0, 100.0)
        self.spin_snap_margin.setSingleStep(2.0)
        self.spin_snap_margin.setSuffix(" mm")
        self.spin_snap_margin.setToolTip(tr(self.lang, "settings_snap_margin_tip"))

        self.chk_snap_en.toggled.connect(self._on_snap_changed)
        self.chk_snap_edges.toggled.connect(self._on_snap_changed)
        self.chk_snap_center.toggled.connect(self._on_snap_changed)
        self.chk_snap_prior.toggled.connect(self._on_snap_changed)
        self.chk_snap_angle.toggled.connect(self._on_snap_changed)
        self.spin_snap_rad.valueChanged.connect(self._on_snap_changed)
        self.spin_snap_margin.valueChanged.connect(self._on_snap_changed)

        fsnap.addRow(self.chk_snap_en)
        fsnap.addRow(self.chk_snap_edges)
        fsnap.addRow(self.chk_snap_center)
        fsnap.addRow(self.chk_snap_prior)
        fsnap.addRow(self.chk_snap_angle)
        fsnap.addRow(tr(self.lang, "settings_snap_threshold") + ":", self.spin_snap_rad)
        fsnap.addRow(tr(self.lang, "settings_snap_margin") + ":", self.spin_snap_margin)
        lay.addWidget(grp_snap)

        # -------------------------------------------------------------
        # 3. Physical Hardware Overlays
        # -------------------------------------------------------------
        grp_ov = QGroupBox(tr(self.lang, "settings_overlays_group"))
        vov = QVBoxLayout(grp_ov)
        self.chk_aruco = QCheckBox(tr(self.lang, "settings_show_aruco"))
        self.chk_aruco.setChecked(self._show_aruco)
        self.chk_fov = QCheckBox(tr(self.lang, "settings_show_fov"))
        self.chk_fov.setChecked(self._show_fov)
        self.chk_parallax = QCheckBox(tr(self.lang, "settings_show_parallax"))
        self.chk_parallax.setChecked(self._show_parallax)
        for chk in (self.chk_aruco, self.chk_fov, self.chk_parallax):
            chk.toggled.connect(self._emit_overlays)
            vov.addWidget(chk)
        lay.addWidget(grp_ov)

        # -------------------------------------------------------------
        # 4. Offline Simulation Sandbox (auto-hidden in LIVE mode!)
        # -------------------------------------------------------------
        self.grp_sim = QGroupBox(tr(self.lang, "settings_sim_group"))
        fsim = QFormLayout(self.grp_sim)

        self.combo_sim_board = QComboBox()
        if ALLOW_SIMULATION_MODE:
            from projects.ewoodx.operations.design.simulation_provider import get_builtin_board_scenarios

            for sid, sc in get_builtin_board_scenarios().items():
                self.combo_sim_board.addItem(sc["name"], sid)

        b_sim_board = QPushButton("Load Simulated Board")
        b_sim_board.clicked.connect(self._load_sim_board)
        row_sb = QHBoxLayout()
        row_sb.addWidget(self.combo_sim_board, stretch=1)
        row_sb.addWidget(b_sim_board)

        self.combo_sim_design = QComboBox()
        self.combo_sim_design.addItem("Progressive Table 2200×1300 mm (DXF 1:1)", "mosaic_large_dxf")
        self.combo_sim_design.addItem("Workshop Panel 960×620 mm (DXF 1:1)", "panel_fit_dxf")
        self.combo_sim_design.addItem("Timber-Frame Assembly 1600×900 mm (DXF 1:1)", "assembly_frame_dxf")
        self.combo_sim_design.addItem("Blueprint Plan 1:5 Scale (PDF)", "blueprint_pdf")
        self.combo_sim_design.addItem("Woodworking Stencil (PNG Image)", "sketch_png")
        b_sim_design = QPushButton("Load Sample")
        b_sim_design.clicked.connect(self._load_sim_design)
        row_sd = QHBoxLayout()
        row_sd.addWidget(self.combo_sim_design, stretch=1)
        row_sd.addWidget(b_sim_design)

        b_bump = QPushButton(tr(self.lang, "settings_sim_bump"))
        b_bump.clicked.connect(self._simulate_bump)

        fsim.addRow(tr(self.lang, "settings_sim_board") + ":", row_sb)
        fsim.addRow(tr(self.lang, "settings_sim_design") + ":", row_sd)
        fsim.addRow(b_bump)
        lay.addWidget(self.grp_sim)

        lay.addStretch()
        scroll.setWidget(body)
        outer.addWidget(scroll, stretch=1)

        # -------------------------------------------------------------
        # 5. TUCKED-AWAY MASTER SETTINGS GATE (Camera & Projector)
        # -------------------------------------------------------------
        grp_master = QGroupBox(tr(self.lang, "settings_master_section").replace("&", "&&"))
        vm = QVBoxLayout(grp_master)
        hint = QLabel(tr(self.lang, "settings_master_hint"))
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #707070; font-size: 11px;")
        vm.addWidget(hint)

        self.btn_master = QPushButton(tr(self.lang, "settings_master_btn").replace("&", "&&"))
        self.btn_master.setProperty("role", "master")
        self.btn_master.clicked.connect(self._request_open_master)
        vm.addWidget(self.btn_master)
        outer.addWidget(grp_master)

        # Close row
        foot = QHBoxLayout()
        foot.addStretch()
        b_ok = QPushButton(tr(self.lang, "btn_close"))
        b_ok.setProperty("role", "primary")
        b_ok.clicked.connect(self.accept)
        foot.addWidget(b_ok)
        outer.addLayout(foot)

    def _sync_from_session(self) -> None:
        snap = self.session.get_state_snapshot()
        mode = snap["input_mode"]
        for i in range(self.combo_mode.count()):
            if self.combo_mode.itemData(i) == mode:
                self.combo_mode.blockSignals(True)
                self.combo_mode.setCurrentIndex(i)
                self.combo_mode.blockSignals(False)
                break

        self.lbl_mode_note.setText(
            tr(self.lang, "settings_input_live_note" if mode == "live" else "settings_input_sim_note")
        )
        # Completely hide Simulation Sandbox when disconnected in LIVE mode!
        self.grp_sim.setVisible(mode == "simulation" and ALLOW_SIMULATION_MODE)

        for i in range(self.combo_policy.count()):
            if self.combo_policy.itemData(i) == snap["stream_policy"]:
                self.combo_policy.blockSignals(True)
                self.combo_policy.setCurrentIndex(i)
                self.combo_policy.blockSignals(False)
                break

        self.spin_deadband.blockSignals(True)
        self.spin_deadband.setValue(float(self.session.jitter_deadband_mm))
        self.spin_deadband.blockSignals(False)

        self.combo_wf.blockSignals(True)
        self.combo_wf.setCurrentIndex(0 if snap["workflow"] == "cut" else 1)
        self.combo_wf.blockSignals(False)

        board = snap.get("board")
        self.spin_thick.blockSignals(True)
        self.spin_thick.setValue(float(board["thickness_mm"]) if board else 0.0)
        self.spin_thick.blockSignals(False)

        tr_cfg = snap.get("transform") or {}
        self.spin_rot.blockSignals(True)
        self.spin_rot.setValue(float(tr_cfg.get("rotation_deg", 0.0)))
        self.spin_rot.blockSignals(False)

        design = snap.get("design")
        can_scale = bool(design and not design.get("scale_locked", True))
        self.spin_scale.setEnabled(can_scale)
        self.btn_apply_scale.setEnabled(can_scale)
        self.btn_vectorize.setEnabled(bool(design and design.get("has_raster", False)))
        self.spin_scale.setValue(float((snap.get("mosaic") or {}).get("effective_scale", 1.0)))

        sc = snap.get("snap_config") or {}
        for w in (
            self.chk_snap_en,
            self.chk_snap_edges,
            self.chk_snap_center,
            self.chk_snap_prior,
            self.chk_snap_angle,
            self.spin_snap_rad,
            self.spin_snap_margin,
        ):
            w.blockSignals(True)
        en = bool(sc.get("enabled", True))
        self.chk_snap_en.setChecked(en)
        self.chk_snap_edges.setChecked(bool(sc.get("snap_edges", True)))
        self.chk_snap_center.setChecked(bool(sc.get("snap_center", True)))
        self.chk_snap_prior.setChecked(bool(sc.get("snap_prior_boards", True)))
        self.chk_snap_angle.setChecked(bool(sc.get("snap_angle", True)))
        self.spin_snap_rad.setValue(float(sc.get("threshold_mm", 18.0)))
        self.spin_snap_margin.setValue(float(sc.get("margin_mm", 0.0)))
        for sub in (
            self.chk_snap_edges,
            self.chk_snap_center,
            self.chk_snap_prior,
            self.chk_snap_angle,
            self.spin_snap_rad,
            self.spin_snap_margin,
        ):
            sub.setEnabled(en)
        for w in (
            self.chk_snap_en,
            self.chk_snap_edges,
            self.chk_snap_center,
            self.chk_snap_prior,
            self.chk_snap_angle,
            self.spin_snap_rad,
            self.spin_snap_margin,
        ):
            w.blockSignals(False)

    def _on_snap_changed(self, *_args) -> None:
        en = self.chk_snap_en.isChecked()
        for sub in (
            self.chk_snap_edges,
            self.chk_snap_center,
            self.chk_snap_prior,
            self.chk_snap_angle,
            self.spin_snap_rad,
            self.spin_snap_margin,
        ):
            sub.setEnabled(en)
        self.session.update_snap_config(
            enabled=en,
            snap_edges=self.chk_snap_edges.isChecked(),
            snap_center=self.chk_snap_center.isChecked(),
            snap_prior_boards=self.chk_snap_prior.isChecked(),
            snap_angle=self.chk_snap_angle.isChecked(),
            threshold_mm=float(self.spin_snap_rad.value()),
            margin_mm=float(self.spin_snap_margin.value()),
        )

    def _on_mode_changed(self) -> None:
        mode = str(self.combo_mode.currentData())
        try:
            self.session.set_input_mode(mode)
        except Exception as exc:
            QMessageBox.warning(self, "Input Mode", str(exc))
        self._sync_from_session()

    def _on_policy_changed(self) -> None:
        pol = str(self.combo_policy.currentData())
        self.session.set_stream_policy(pol)

    def _set_plate_thickness(self, val: float) -> None:
        self.spin_thick.setValue(val)
        self.session.set_board_thickness(val)

    def _apply_scale(self) -> None:
        self.session.update_transform(scale=float(self.spin_scale.value()), confirm_scale=True)
        self._sync_from_session()

    def _vectorize_image(self) -> None:
        try:
            self.session.vectorize_current_raster()
            self._sync_from_session()
        except Exception as exc:
            QMessageBox.warning(self, "Vectorize", str(exc))

    def _emit_overlays(self) -> None:
        self.overlays_changed.emit(
            self.chk_aruco.isChecked(),
            self.chk_fov.isChecked(),
            self.chk_parallax.isChecked(),
        )

    def _load_board_json_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Load Board Measurement JSON", "", "JSON Files (*.json)")
        if not path:
            return
        try:
            with open(path, "rb") as fh:
                self.session.load_board_json_bytes(fh.read(), path.split("\\")[-1].split("/")[-1])
            self._sync_from_session()
        except Exception as exc:
            QMessageBox.warning(self, "Board JSON Error", str(exc))

    def _load_runtime_json(self) -> None:
        try:
            self.session.load_runtime_board()
            self._sync_from_session()
        except Exception as exc:
            QMessageBox.information(self, "Runtime JSON", str(exc))

    def _load_sim_board(self) -> None:
        sid = str(self.combo_sim_board.currentData())
        try:
            self.session.load_simulation_board(sid)
            self._sync_from_session()
        except Exception as exc:
            QMessageBox.warning(self, "Simulation", str(exc))

    def _load_sim_design(self) -> None:
        sid = str(self.combo_sim_design.currentData())
        try:
            self.session.load_simulation_design(sid)
            self._sync_from_session()
        except Exception as exc:
            QMessageBox.warning(self, "Simulation", str(exc))

    def _simulate_bump(self) -> None:
        try:
            self.session.rescan_moved_board(dx_mm=85.0, dy_mm=-35.0, d_angle_deg=6.0, auto_project=True)
            self._sync_from_session()
        except Exception as exc:
            QMessageBox.warning(self, "Re-Scan", str(exc))

    def _request_open_master(self) -> None:
        reply = QMessageBox.question(
            self,
            tr(self.lang, "master_confirm_title"),
            tr(self.lang, "master_confirm_body"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.open_master_requested.emit()
