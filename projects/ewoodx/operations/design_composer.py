"""
Core Stateful Session Engine for WX — eWoodX Native Desktop Application.

100% pure Python (ZERO FastAPI, ZERO HTTP, ZERO browser dependencies).
Coordinates:
  - Strict separation between LIVE HARDWARE and SIMULATION (fake input) modes.
  - Real-time streaming from Prottay's EWoodXStreamHost with jitter deadband,
    Freeze-on-Cut safety (hands/saw won't disturb projected cut lines), and
    live SE(2) rigid tracking.
  - Physical hardware limitations analysis (1780x1040 table, 4 corner ArUco
    keep-out zones, 3D thickness parallax, calibrated projector FOV clipping,
    single-mode aspect ratio warnings, CaptureSync light-interference check).
  - Full Design-to-Projection workflow:
      * New Project / New Projection reset (`new_project()`)
      * DXF (1:1 locked), PDF (1:1 or scaled), Image (scalable + vectorize)
      * Progressive heterogeneous nesting + straight Joint Cut Lines + trim offcuts
      * Assembly Parts Cut List (OBB & AABB) + ready checklist + CSV export
      * Rigid SE(2) Re-Scan recovery for accidentally bumped boards
      * Direct element selection, move, scale, rotate, delete, and Undo (Ctrl+Z)
"""

from __future__ import annotations

import copy
import json
import math
import threading
import time
from typing import Any, Callable

from projects.ewoodx.config import (
    ENABLE_SYNCHRONIZATION,
    PROJECTOR_OFFSET_X_MM,
    PROJECTOR_OFFSET_Y_MM,
    TABLE_HEIGHT_MM,
    TABLE_WIDTH_MM,
)
from projects.ewoodx.config import ALLOW_SIMULATION_MODE
from projects.ewoodx.operations.design.settings_store import (
    load_user_settings,
    save_user_settings,
)
from framework.design.parsers import (
    ParsedDesign,
    parse_design_file,
    vectorize_raster_contours,
)
from framework.design.mosaic_engine import (
    CompletedRegion,
    DesignTransform,
    MosaicConfig,
    MosaicEngine,
    compute_board_edge_fiducials,
    effective_scale,
    reanchor_transform_to_moved_board,
    suggest_next_board_placement,
    workspace_to_scaled_design,
)
from projects.ewoodx.operations.design.physical_limits import analyze_physical_limits
from framework.design.snap_engine import (
    SnapConfig,
    snap_rotation_to_board,
)
from projects.ewoodx.operations.streaming.design_stream_service import (
    DesignStreamService,
    build_ewoodx_projector_payload,
    extract_board_summary,
    load_latest_runtime_measurement,
    normalize_input_board_json,
)


class EWoodXDesignComposer:
    """Thread-safe domain controller for the native WX desktop application."""

    def __init__(
        self,
        input_mode: str | None = None,
        start_with_demo: bool = False,
    ) -> None:
        self._lock = threading.RLock()
        self._listeners: list[Callable[[dict[str, Any]], None]] = []

        self.user_settings = load_user_settings()
        requested_mode = (input_mode or self.user_settings.get("input_mode") or "simulation").lower()
        if not ALLOW_SIMULATION_MODE or requested_mode not in ("live", "simulation"):
            requested_mode = "live"
        self.input_mode: str = requested_mode  # "live" | "simulation"

        self.stream_policy: str = str(self.user_settings.get("stream_policy", "realtime_follow"))
        self.jitter_deadband_mm: float = float(self.user_settings.get("jitter_deadband_mm", 1.5))
        self.jitter_deadband_deg: float = float(self.user_settings.get("jitter_deadband_deg", 0.35))
        self.auto_publish_projector: bool = bool(self.user_settings.get("auto_publish_projector", True))
        self.equipment: str = str(self.user_settings.get("sensing_equipment", "webcam"))
        self.segmentation_mode: str = str(self.user_settings.get("segmentation_mode", "multi"))
        self.workflow: str = "cut"  # "cut" | "assembly"

        self.table_width_mm: float = float(TABLE_WIDTH_MM)
        self.table_height_mm: float = float(TABLE_HEIGHT_MM)

        self.measurement: dict[str, Any] | None = None
        self.board_summary: dict[str, Any] | None = None
        self.pending_live_measurement: dict[str, Any] | None = None

        self.design: ParsedDesign | None = None
        self.transform = DesignTransform()
        self.mosaic = MosaicConfig(mode="progressive")
        self.snap_config = SnapConfig(
            enabled=bool(self.user_settings.get("snap_enabled", True)),
            snap_edges=bool(self.user_settings.get("snap_edges", True)),
            snap_center=bool(self.user_settings.get("snap_center", True)),
            snap_prior_boards=bool(self.user_settings.get("snap_prior_boards", True)),
            snap_angle=bool(self.user_settings.get("snap_angle", True)),
            threshold_mm=float(self.user_settings.get("snap_threshold_mm", 18.0)),
            margin_mm=float(self.user_settings.get("snap_margin_mm", 0.0)),
        )
        self.completed_regions: list[CompletedRegion] = []
        self.reviewing_region_index: int | None = None
        self._live_backup: dict[str, Any] | None = None
        self.prepared_part_ids: set[str] = set()
        self.last_rescan: dict[str, Any] | None = None
        self._design_undo_stack: list[dict[str, Any]] = []
        self.selected_element_id: str | None = None

        self.projector_display: dict[str, Any] = {
            "show_board_contour": True,
            "show_hud": True,
            "blanked": True,
            "mirror_x": False,
            "mirror_y": False,
            "fine_offset_x_mm": float(PROJECTOR_OFFSET_X_MM),
            "fine_offset_y_mm": float(PROJECTOR_OFFSET_Y_MM),
            "raster_mode": "invert_high_contrast",
            "raster_opacity": 0.9,
            "line_width_px": 2.5,
        }

        self.revision: int = 0
        self._last_realtime_apply_mono: float = 0.0

        self.stream_bridge = DesignStreamService(
            on_measurement=self._on_live_stream_measurement,
        )

        # Initialize startup board according to mode (NEVER fake in LIVE mode!)
        if self.input_mode == "simulation" and ALLOW_SIMULATION_MODE:
            from projects.ewoodx.operations.design.simulation_provider import get_builtin_board_scenarios

            scenarios = get_builtin_board_scenarios()
            self.measurement = normalize_input_board_json(
                scenarios["board_1200x800"]["measurement"],
                source_name="SIM: Standard board 1200 × 800 mm",
            )
            self.board_summary = extract_board_summary(self.measurement)
            if start_with_demo:
                self.load_simulation_preset("progressive_demo")
        else:
            # LIVE mode: only load real runtime file if present on disk
            rt_meas, _ = load_latest_runtime_measurement()
            if rt_meas is not None:
                self.measurement = rt_meas
                self.board_summary = extract_board_summary(rt_meas)

        self.revision = 1

    # -----------------------------------------------------------------
    # Observer pattern (for native PySide6 Qt Signals)
    # -----------------------------------------------------------------

    def add_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    # -----------------------------------------------------------------
    # Input Mode (LIVE HARDWARE vs SIMULATION disconnect)
    # -----------------------------------------------------------------

    def set_input_mode(self, mode: str) -> dict[str, Any]:
        mode = mode.strip().lower()
        if mode not in ("live", "simulation"):
            raise ValueError(f"Unsupported input mode: {mode}")
        if mode == "simulation" and not ALLOW_SIMULATION_MODE:
            raise PermissionError("Simulation mode is disabled by projects.ewoodx.config.design.ALLOW_SIMULATION_MODE = False.")

        with self._lock:
            if mode == self.input_mode:
                return self.get_state_snapshot()
            self.input_mode = mode
            self.user_settings["input_mode"] = mode
            save_user_settings({"input_mode": mode})

            if mode == "live":
                # Completely detach from any fake/simulated board!
                if self.measurement and str(self.measurement.get("source", "")).startswith("SIM"):
                    self.measurement = None
                    self.board_summary = None
                # Load real runtime measurement if available on disk
                if self.measurement is None:
                    rt_meas, _ = load_latest_runtime_measurement()
                    if rt_meas is not None:
                        self.measurement = rt_meas
                        self.board_summary = extract_board_summary(rt_meas)
            else:
                if self.measurement is None:
                    from projects.ewoodx.operations.design.simulation_provider import get_builtin_board_scenarios

                    sc = get_builtin_board_scenarios()["board_1200x800"]
                    self.measurement = normalize_input_board_json(
                        sc["measurement"],
                        source_name=f"SIM: {sc['name']}",
                    )
                    self.board_summary = extract_board_summary(self.measurement)

        return self._notify_change()

    def _require_simulation_mode(self) -> None:
        if not ALLOW_SIMULATION_MODE or self.input_mode != "simulation":
            raise PermissionError(
                "Simulation generators are disconnected in LIVE HARDWARE mode. "
                "Switch Input Mode to SIMULATION in Settings to use offline sandbox boards."
            )

    def set_stream_policy(self, policy: str) -> dict[str, Any]:
        if policy not in ("realtime_follow", "freeze_on_cut", "manual_scan"):
            raise ValueError(f"Unsupported stream policy: {policy}")
        with self._lock:
            self.stream_policy = policy
            self.user_settings["stream_policy"] = policy
            save_user_settings({"stream_policy": policy})
        return self._notify_change()

    def update_operator_preferences(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "stream_policy" in updates and updates["stream_policy"] in (
                "realtime_follow",
                "freeze_on_cut",
                "manual_scan",
            ):
                self.stream_policy = str(updates["stream_policy"])
            if "jitter_deadband_mm" in updates:
                self.jitter_deadband_mm = max(0.0, float(updates["jitter_deadband_mm"]))
            if "jitter_deadband_deg" in updates:
                self.jitter_deadband_deg = max(0.0, float(updates["jitter_deadband_deg"]))
            if "auto_publish_projector" in updates:
                self.auto_publish_projector = bool(updates["auto_publish_projector"])
            if "sensing_equipment" in updates:
                self.equipment = str(updates["sensing_equipment"])
            if "segmentation_mode" in updates:
                self.segmentation_mode = str(updates["segmentation_mode"])
            if "workflow" in updates and updates["workflow"] in ("cut", "assembly"):
                self.workflow = str(updates["workflow"])
            self.user_settings = save_user_settings(updates)
        return self._notify_change()

    def refresh_hardware_config(self) -> dict[str, Any]:
        """Reload table dimensions & projector offsets after Master Settings edits."""
        from projects.ewoodx.config import projection as proj_cfg, sensing as sense_cfg

        with self._lock:
            self.table_width_mm = float(sense_cfg.TABLE_WIDTH_MM)
            self.table_height_mm = float(sense_cfg.TABLE_HEIGHT_MM)
            self.projector_display["fine_offset_x_mm"] = float(proj_cfg.PROJECTOR_OFFSET_X_MM)
            self.projector_display["fine_offset_y_mm"] = float(proj_cfg.PROJECTOR_OFFSET_Y_MM)
        return self._notify_change()

    # -----------------------------------------------------------------
    # New Project / New Projection
    # -----------------------------------------------------------------

    def new_project(self, keep_current_board: bool = True) -> dict[str, Any]:
        """
        Start a brand-new projection job:
        - Clears active design, stamped progressive boards, undo stack, parts checklist,
          element selection, and rescan overlay.
        - Blanks projector output cleanly (both local & remote Prottay projector).
        - Keeps the live scanned board on the table by default so you can immediately
          drop a new DXF/PDF/Image onto it.
        """
        with self._lock:
            self.design = None
            self.transform = DesignTransform()
            self.mosaic.active_tile_index = 0
            self.completed_regions = []
            self.reviewing_region_index = None
            self._live_backup = None
            self.prepared_part_ids = set()
            self.last_rescan = None
            self._design_undo_stack = []
            self.selected_element_id = None
            self.projector_display["blanked"] = True
            if not keep_current_board:
                self.measurement = None
                self.board_summary = None
                self.pending_live_measurement = None

            if self.stream_bridge.connected:
                self.stream_bridge.publish_blank()

        return self._notify_change()

    # -----------------------------------------------------------------
    # Real-Time Stream Intake (Prottay EWoodXStreamHost)
    # -----------------------------------------------------------------

    def _board_bounds_tuple(self) -> tuple[float, float, float, float]:
        if self.board_summary and "bounds" in self.board_summary:
            b = self.board_summary["bounds"]
            return (b["min_x"], b["min_y"], b["max_x"], b["max_y"])
        # Safe centered fallback window inside ArUco margins when no board scanned yet
        m = 180.0
        return (m, m, max(m + 200.0, self.table_width_mm - m), max(m + 200.0, self.table_height_mm - m))

    def _on_live_stream_measurement(self, prepared: dict[str, Any]) -> None:
        now = time.monotonic()
        should_notify = False
        with self._lock:
            # Always keep latest live frame buffered
            self.pending_live_measurement = copy.deepcopy(prepared)

            # In simulation mode, live camera frames do NOT overwrite sandbox boards
            # unless user switches to LIVE mode.
            if self.input_mode != "live":
                return

            # Policy 1: Manual scan only updates when user hits Re-Scan
            if self.stream_policy == "manual_scan":
                return

            # Policy 2: Freeze-on-Cut protects active cutting from hand/saw occlusion!
            if self.stream_policy == "freeze_on_cut" and not self.projector_display.get("blanked", True):
                return

            # Throttle high-rate 30 Hz camera stream to smooth UI/projector cadence
            if now - self._last_realtime_apply_mono < 0.065:
                return

            # Deadband jitter filter when a board is already loaded
            if self.board_summary is not None:
                new_sum = extract_board_summary(prepared)
                if new_sum is None:
                    return
                old_b = self.board_summary["bounds"]
                new_b = new_sum["bounds"]
                dist = math.hypot(new_b["center_x"] - old_b["center_x"], new_b["center_y"] - old_b["center_y"])
                ang_diff = abs(((new_sum["angle_deg"] - self.board_summary["angle_deg"] + 90.0) % 180.0) - 90.0)
                size_diff = max(
                    abs(new_sum["length_mm"] - self.board_summary["length_mm"]),
                    abs(new_sum["width_mm"] - self.board_summary["width_mm"]),
                )
                thick_diff = abs(new_sum["thickness_mm"] - self.board_summary["thickness_mm"])
                if (
                    dist < self.jitter_deadband_mm
                    and ang_diff < self.jitter_deadband_deg
                    and size_diff < max(3.0, self.jitter_deadband_mm * 2.0)
                    and thick_diff < 0.5
                ):
                    return

            self._last_realtime_apply_mono = now
            self._apply_new_measurement_locked(prepared, is_realtime_frame=True)
            should_notify = True

        if should_notify:
            self._notify_change()

    def _apply_new_measurement_locked(
        self,
        prepared: dict[str, Any],
        is_realtime_frame: bool = False,
    ) -> None:
        old_summary = self.board_summary
        prev_id = str(old_summary.get("timber_id", "")) if old_summary else ""
        old_contours = copy.deepcopy(old_summary.get("contours_mm") or []) if old_summary else []
        old_bounds = self._board_bounds_tuple()

        self.measurement = prepared
        self.board_summary = extract_board_summary(prepared)
        if self.board_summary is None:
            return
        new_id = str(self.board_summary.get("timber_id", ""))

        if self.reviewing_region_index is not None:
            self.reviewing_region_index = None
            self._live_backup = None

        # Sync board thickness with remote Prottay projector if connected
        if self.stream_bridge.connected:
            self.stream_bridge.set_remote_projector_thickness(self.board_summary["thickness_mm"])

        if self.design is None or old_summary is None:
            self.last_rescan = None
            return

        # Check if same physical board shifted (rigid SE(2) tracking) vs different reclaimed board
        size_diff = max(
            abs(self.board_summary["length_mm"] - old_summary["length_mm"]),
            abs(self.board_summary["width_mm"] - old_summary["width_mm"]),
        )
        same_physical_board = size_diff <= 25.0 and (is_realtime_frame or self.transform.locked_to_board)

        if same_physical_board and (self.transform.locked_to_board or is_realtime_frame):
            new_off_x, new_off_y, new_rot, delta_info = reanchor_transform_to_moved_board(
                design=self.design,
                transform=self.transform,
                old_contours_mm=old_contours,
                old_bounds=old_bounds,
                new_contours_mm=self.board_summary.get("contours_mm"),
                new_bounds=self._board_bounds_tuple(),
            )
            self.transform.offset_x_mm = new_off_x
            self.transform.offset_y_mm = new_off_y
            self.transform.rotation_deg = new_rot
            b = self.board_summary["bounds"]
            self.transform.board_rel_x_mm = self.transform.offset_x_mm - b["min_x"]
            self.transform.board_rel_y_mm = self.transform.offset_y_mm - b["min_y"]
            if (
                abs(delta_info["dx_mm"]) > 0.5
                or abs(delta_info["dy_mm"]) > 0.5
                or abs(delta_info["d_angle_deg"]) > 0.15
            ):
                self.last_rescan = {**delta_info, "prev_contours_mm": old_contours}
        elif self.mosaic.mode == "progressive" and (new_id != prev_id or size_diff > 25.0):
            self.last_rescan = None
            off_x, off_y, rot_deg = suggest_next_board_placement(
                design=self.design,
                transform=self.transform,
                board_bounds=self._board_bounds_tuple(),
                completed_regions=self.completed_regions,
                board_contours_mm=self.board_summary.get("contours_mm"),
                overlap_mm=self.mosaic.overlap_mm,
            )
            self.transform.offset_x_mm = off_x
            self.transform.offset_y_mm = off_y
            self.transform.rotation_deg = rot_deg
        else:
            self.last_rescan = None

    # -----------------------------------------------------------------
    # Snapshot & Notification
    # -----------------------------------------------------------------

    def _compute_snapshot_locked(self) -> tuple[dict[str, Any], dict[str, Any]]:
        board_contours = self.board_summary.get("contours_mm") if self.board_summary else None
        mosaic_result = MosaicEngine.compute(
            design=self.design,
            transform=self.transform,
            board_bounds=self._board_bounds_tuple(),
            table_size_mm=(self.table_width_mm, self.table_height_mm),
            mosaic_cfg=self.mosaic,
            board_contours_mm=board_contours,
            completed_regions=self.completed_regions,
            reviewing_region_index=self.reviewing_region_index,
            prepared_part_ids=self.prepared_part_ids,
        )

        tiles = mosaic_result["tiles"]
        if tiles and self.mosaic.active_tile_index >= len(tiles):
            self.mosaic.active_tile_index = len(tiles) - 1
            mosaic_result = MosaicEngine.compute(
                design=self.design,
                transform=self.transform,
                board_bounds=self._board_bounds_tuple(),
                table_size_mm=(self.table_width_mm, self.table_height_mm),
                mosaic_cfg=self.mosaic,
                board_contours_mm=board_contours,
                completed_regions=self.completed_regions,
                reviewing_region_index=self.reviewing_region_index,
                prepared_part_ids=self.prepared_part_ids,
            )

        ewoodx_payload = build_ewoodx_projector_payload(
            measurement=self.measurement,
            mosaic_result=mosaic_result,
            show_board_contour=bool(self.projector_display.get("show_board_contour", True)),
        )

        physical = analyze_physical_limits(
            board_summary=self.board_summary,
            projection_geometry=mosaic_result.get("projection_geometry"),
            table_w_mm=self.table_width_mm,
            table_h_mm=self.table_height_mm,
            equipment=self.equipment,
            segmentation_mode=self.segmentation_mode,
            projector_active=not bool(self.projector_display.get("blanked", True)),
            sync_enabled=bool(ENABLE_SYNCHRONIZATION),
            input_mode=self.input_mode,
            fine_offset_x_mm=float(self.projector_display.get("fine_offset_x_mm", 0.0)),
            fine_offset_y_mm=float(self.projector_display.get("fine_offset_y_mm", 0.0)),
        )

        snapshot = {
            "revision": self.revision,
            "input_mode": self.input_mode,
            "simulation_allowed": bool(ALLOW_SIMULATION_MODE),
            "stream_policy": self.stream_policy,
            "workflow": self.workflow,
            "workspace": {
                "table_width_mm": self.table_width_mm,
                "table_height_mm": self.table_height_mm,
            },
            "board": self.board_summary,
            "has_pending_live_frame": self.pending_live_measurement is not None,
            "design": self.design.to_summary_dict() if self.design else None,
            "transform": self.transform.to_dict(),
            "snap_config": self.snap_config.to_dict(),
            "mosaic_config": self.mosaic.to_dict(),
            "mosaic": mosaic_result,
            "physical_limits": physical,
            "projector_display": copy.deepcopy(self.projector_display),
            "stream": self.stream_bridge.status(),
            "rescan": copy.deepcopy(self.last_rescan),
            "selected_element_id": self.selected_element_id,
            "can_undo_design": len(self._design_undo_stack) > 0,
            "ewoodx_payload": ewoodx_payload,
        }
        return snapshot, ewoodx_payload

    def get_state_snapshot(self) -> dict[str, Any]:
        with self._lock:
            snapshot, _ = self._compute_snapshot_locked()
            return snapshot

    def get_ewoodx_payload(self) -> dict[str, Any]:
        with self._lock:
            _, payload = self._compute_snapshot_locked()
            return payload

    def _notify_change(self) -> dict[str, Any]:
        with self._lock:
            self.revision += 1
            snapshot, payload = self._compute_snapshot_locked()
            if self.stream_bridge.connected and self.auto_publish_projector:
                if self.projector_display.get("blanked", False):
                    self.stream_bridge.publish_blank()
                else:
                    self.stream_bridge.publish_projection(payload)
            listeners = list(self._listeners)

        for cb in listeners:
            try:
                cb(snapshot)
            except Exception:
                pass
        return snapshot

    # -----------------------------------------------------------------
    # Board Input (LIVE + JSON + isolated SIMULATION)
    # -----------------------------------------------------------------

    def load_board_json_bytes(self, raw_bytes: bytes, filename: str) -> dict[str, Any]:
        raw = json.loads(raw_bytes.decode("utf-8"))
        prepared = normalize_input_board_json(raw, source_name=filename)
        with self._lock:
            self._apply_new_measurement_locked(prepared)
        return self._notify_change()

    def load_runtime_board(self) -> tuple[dict[str, Any], str]:
        prepared, path_str = load_latest_runtime_measurement()
        if prepared is None or path_str is None:
            raise FileNotFoundError("No timber_*_measurement.json found in projector_runtime/.")
        with self._lock:
            self._apply_new_measurement_locked(prepared)
        return self._notify_change(), path_str

    def set_board_thickness(self, thickness_mm: float) -> dict[str, Any]:
        val = max(0.0, float(thickness_mm))
        with self._lock:
            if self.measurement is not None:
                self.measurement["thickness_mm"] = val
                self.measurement["timber_thickness_mm"] = val
                self.measurement["thickness_source"] = "manual"
                self.board_summary = extract_board_summary(self.measurement)
            if self.stream_bridge.connected:
                self.stream_bridge.set_remote_projector_thickness(val)
        return self._notify_change()

    def load_simulation_board(self, scenario_id: str) -> dict[str, Any]:
        self._require_simulation_mode()
        from projects.ewoodx.operations.design.simulation_provider import get_builtin_board_scenarios

        scenarios = get_builtin_board_scenarios()
        if scenario_id not in scenarios:
            raise KeyError(f"Simulation board not found: {scenario_id}")
        sc = scenarios[scenario_id]
        prepared = normalize_input_board_json(sc["measurement"], source_name=f"SIM: {sc['name']}")
        with self._lock:
            self._apply_new_measurement_locked(prepared)
        return self._notify_change()

    def set_simulation_custom_board(
        self,
        length_mm: float,
        width_mm: float,
        thickness_mm: float = 20.0,
        angle_deg: float = 0.0,
    ) -> dict[str, Any]:
        self._require_simulation_mode()
        from projects.ewoodx.operations.design.simulation_provider import make_custom_board_measurement

        raw = make_custom_board_measurement(
            length_mm=length_mm,
            width_mm=width_mm,
            thickness_mm=thickness_mm,
            angle_deg=angle_deg,
            center_x_mm=self.table_width_mm * 0.5,
            center_y_mm=self.table_height_mm * 0.5,
            timber_id=f"SIM-{int(length_mm)}x{int(width_mm)}",
        )
        prepared = normalize_input_board_json(raw, source_name=f"SIM: {int(length_mm)}×{int(width_mm)} mm")
        with self._lock:
            self._apply_new_measurement_locked(prepared)
        return self._notify_change()

    def load_simulation_design(self, sample_id: str) -> dict[str, Any]:
        self._require_simulation_mode()
        from projects.ewoodx.operations.design.simulation_provider import (
            generate_sample_assembly_dxf,
            generate_sample_blueprint_pdf,
            generate_sample_fitting_dxf,
            generate_sample_mosaic_dxf,
            generate_sample_sketch_png,
        )

        mapping = {
            "panel_fit_dxf": (generate_sample_fitting_dxf, "sample_panel_960x620mm.dxf", True),
            "mosaic_large_dxf": (generate_sample_mosaic_dxf, "sample_table_2200x1300mm.dxf", True),
            "assembly_frame_dxf": (generate_sample_assembly_dxf, "sample_assembly_frame_1600x900mm.dxf", False),
            "blueprint_pdf": (generate_sample_blueprint_pdf, "sample_blueprint_1to5.pdf", False),
            "sketch_png": (generate_sample_sketch_png, "sample_stencil_image.png", False),
        }
        if sample_id not in mapping:
            raise KeyError(f"Simulation design not found: {sample_id}")
        gen_fn, fname, auto_m = mapping[sample_id]
        if sample_id == "assembly_frame_dxf":
            self.workflow = "assembly"
        return self.load_design_bytes(gen_fn(), fname, auto_mosaic_if_large=auto_m)

    def load_simulation_preset(self, preset_id: str) -> dict[str, Any]:
        self._require_simulation_mode()
        if preset_id == "progressive_demo":
            self.load_simulation_board("board_1200x800")
            self.mosaic.mode = "progressive"
            self.mosaic.overlap_mm = 0.0
            self.load_simulation_design("mosaic_large_dxf")
            self.commit_current_board()
            return self.load_simulation_board("board_1100x800_angled")
        if preset_id == "assembly_demo":
            self.load_simulation_board("board_1200x800")
            self.workflow = "assembly"
            self.mosaic.mode = "progressive"
            return self.load_simulation_design("assembly_frame_dxf")
        if preset_id == "aruco_warning_demo":
            self.load_simulation_board("board_aruco_warning")
            self.mosaic.mode = "progressive"
            return self.load_simulation_design("panel_fit_dxf")
        raise KeyError(f"Unknown simulation preset: {preset_id}")

    # -----------------------------------------------------------------
    # Re-Scan / SE(2) Moved-Board Recovery (with CaptureSync blanking!)
    # -----------------------------------------------------------------

    def rescan_moved_board(
        self,
        dx_mm: float | None = None,
        dy_mm: float | None = None,
        d_angle_deg: float | None = None,
        measurement: dict[str, Any] | None = None,
        auto_project: bool = True,
    ) -> dict[str, Any]:
        """
        Re-scan an accidentally moved board and rigidly re-anchor the digital
        drawing via SE(2) so every cut line lands on the exact same physical mm.

        - In LIVE mode: uses latest real-time stream measurement or runtime JSON
          (never generates fake shifts!). Requests brief projector blanking when
          connected to EWoodXStreamHost to avoid camera light interference.
        - In SIMULATION mode: accepts explicit shift or simulates a safe bump
          inside the 1780x1040 ArUco-clear zone.
        """
        blank_sid: str | None = None
        if self.input_mode == "live" and self.stream_bridge.connected and measurement is None:
            blank_sid = self.stream_bridge.request_projector_blank()
            if blank_sid:
                time.sleep(0.15)

        try:
            with self._lock:
                if self.reviewing_region_index is not None:
                    self._restore_live_backup_locked()

                old_summary = self.board_summary
                old_contours = copy.deepcopy(old_summary.get("contours_mm") or []) if old_summary else []
                old_bounds = self._board_bounds_tuple()
                old_b = old_summary["bounds"] if old_summary else None

                prepared: dict[str, Any] | None = None
                source_mode = "rescan"

                if measurement is not None:
                    prepared = normalize_input_board_json(measurement, source_name="Re-scan JSON")
                    source_mode = "payload"
                elif dx_mm is not None or dy_mm is not None or d_angle_deg is not None:
                    self._require_simulation_mode()
                    if self.measurement is None:
                        raise ValueError("No board loaded to shift.")
                    from projects.ewoodx.operations.design.simulation_provider import rigid_shift_measurement

                    shifted = rigid_shift_measurement(
                        self.measurement,
                        float(dx_mm or 0.0),
                        float(dy_mm or 0.0),
                        float(d_angle_deg or 0.0),
                    )
                    prepared = normalize_input_board_json(shifted, source_name="SIM: Re-scan (shifted)")
                    source_mode = "simulated"
                elif self.input_mode == "live":
                    # LIVE HARDWARE ONLY: read buffered live stream frame or runtime file
                    if self.pending_live_measurement is not None:
                        prepared = copy.deepcopy(self.pending_live_measurement)
                        source_mode = "live_stream"
                    else:
                        rt_meas, rt_path = load_latest_runtime_measurement()
                        if rt_meas is not None:
                            prepared = rt_meas
                            source_mode = f"runtime:{rt_path}"
                    if prepared is None:
                        raise RuntimeError(
                            "No live camera measurement received yet. Start Stream Host & Sensing "
                            "in Master Settings or connect to the camera rig."
                        )
                else:
                    # SIMULATION mode: simulate a realistic bump safely inside ArUco clear zone
                    if self.measurement is None or old_b is None:
                        raise ValueError("No board loaded to re-scan.")
                    from projects.ewoodx.operations.design.simulation_provider import rigid_shift_measurement

                    margin = 175.0
                    room_r = self.table_width_mm - margin - old_b["max_x"]
                    room_l = old_b["min_x"] - margin
                    room_d = self.table_height_mm - margin - old_b["max_y"]
                    room_u = old_b["min_y"] - margin
                    sdx = min(85.0, max(25.0, room_r * 0.7)) if room_r >= room_l else -min(85.0, max(25.0, room_l * 0.7))
                    sdy = -min(40.0, max(15.0, room_u * 0.65)) if room_u >= room_d else min(40.0, max(15.0, room_d * 0.65))
                    sdang = 4.2 if old_summary["angle_deg"] <= 8.0 else -4.2
                    shifted = rigid_shift_measurement(self.measurement, sdx, sdy, sdang)
                    prepared = normalize_input_board_json(shifted, source_name="SIM: Re-scan (bumped)")
                    source_mode = "simulated"

                self.measurement = prepared
                self.board_summary = extract_board_summary(prepared)
                if self.board_summary is None:
                    raise ValueError("Re-scanned measurement contains no valid board geometry.")

                new_contours = self.board_summary.get("contours_mm") or []
                new_bounds = self._board_bounds_tuple()

                delta_info: dict[str, Any] = {
                    "dx_mm": 0.0,
                    "dy_mm": 0.0,
                    "d_angle_deg": 0.0,
                    "prev_center_mm": [old_b["center_x"], old_b["center_y"]] if old_b else [0.0, 0.0],
                    "new_center_mm": [
                        self.board_summary["bounds"]["center_x"],
                        self.board_summary["bounds"]["center_y"],
                    ],
                    "size_diff_mm": 0.0,
                    "size_match": True,
                    "source_mode": source_mode,
                    "prev_contours_mm": old_contours,
                }

                if self.design is not None and old_summary is not None:
                    new_off_x, new_off_y, new_rot, d_info = reanchor_transform_to_moved_board(
                        design=self.design,
                        transform=self.transform,
                        old_contours_mm=old_contours,
                        old_bounds=old_bounds,
                        new_contours_mm=new_contours,
                        new_bounds=new_bounds,
                    )
                    self.transform.offset_x_mm = new_off_x
                    self.transform.offset_y_mm = new_off_y
                    self.transform.rotation_deg = new_rot
                    b = self.board_summary["bounds"]
                    self.transform.board_rel_x_mm = self.transform.offset_x_mm - b["min_x"]
                    self.transform.board_rel_y_mm = self.transform.offset_y_mm - b["min_y"]
                    delta_info = {**d_info, "source_mode": source_mode, "prev_contours_mm": old_contours}

                self.last_rescan = delta_info
                if auto_project:
                    self.projector_display["blanked"] = False
        finally:
            if blank_sid:
                self.stream_bridge.request_projector_restore(blank_sid)

        snap = self._notify_change()
        return {"rescanned": True, "rescan": delta_info, "state": snap}

    # -----------------------------------------------------------------
    # Design Import, Scaling, Layers & Direct Element Editing
    # -----------------------------------------------------------------

    def load_design_bytes(
        self,
        raw_bytes: bytes,
        filename: str,
        unit_override: str | None = None,
        pdf_page_index: int = 0,
        auto_mosaic_if_large: bool = False,
    ) -> dict[str, Any]:
        parsed = parse_design_file(
            raw_bytes=raw_bytes,
            filename=filename,
            unit_override=unit_override,
            pdf_page_index=pdf_page_index,
        )
        for idx, pl in enumerate(parsed.polylines):
            pl["id"] = f"E{idx + 1:04d}"

        with self._lock:
            self.design = parsed
            self.transform = DesignTransform(scale=1.0, locked_to_board=False)
            self.mosaic.active_tile_index = 0
            self.completed_regions = []
            self.reviewing_region_index = None
            self._live_backup = None
            self.prepared_part_ids = set()
            self.last_rescan = None
            self._design_undo_stack = []
            self.selected_element_id = None

            bx0, by0, bx1, by1 = self._board_bounds_tuple()
            bw, bh = bx1 - bx0, by1 - by0
            exceeds = parsed.base_width_mm > bw + 1.0 or parsed.base_height_mm > bh + 1.0

            if self.mosaic.mode == "progressive":
                off_x, off_y, rot_deg = suggest_next_board_placement(
                    design=self.design,
                    transform=self.transform,
                    board_bounds=(bx0, by0, bx1, by1),
                    completed_regions=self.completed_regions,
                    board_contours_mm=self.board_summary.get("contours_mm") if self.board_summary else None,
                    overlap_mm=self.mosaic.overlap_mm,
                )
                self.transform.offset_x_mm = off_x
                self.transform.offset_y_mm = off_y
                self.transform.rotation_deg = rot_deg
            elif auto_mosaic_if_large and exceeds:
                self.mosaic.mode = "mosaic"
                self._fit_mosaic_origin_locked()
            else:
                self._center_design_on_board_locked()

        return self._notify_change()

    def _center_design_on_board_locked(self) -> None:
        if self.design is None:
            return
        bx0, by0, bx1, by1 = self._board_bounds_tuple()
        s = effective_scale(self.design, self.transform)
        sw = self.design.base_width_mm * s
        sh = self.design.base_height_mm * s
        self.transform.offset_x_mm = 0.5 * (bx0 + bx1) - sw * 0.5
        self.transform.offset_y_mm = 0.5 * (by0 + by1) - sh * 0.5
        if self.transform.locked_to_board:
            self.transform.board_rel_x_mm = self.transform.offset_x_mm - bx0
            self.transform.board_rel_y_mm = self.transform.offset_y_mm - by0

    def _fit_mosaic_origin_locked(self) -> None:
        if self.design is None:
            return
        proj_win = MosaicEngine.resolve_projection_window(
            self._board_bounds_tuple(),
            (self.table_width_mm, self.table_height_mm),
            self.mosaic,
        )
        self.transform.offset_x_mm = proj_win["x0"]
        self.transform.offset_y_mm = proj_win["y0"]
        self.mosaic.active_tile_index = 0

    def vectorize_current_raster(
        self,
        threshold: int = 160,
        invert: bool = True,
        simplify_mm: float = 1.2,
    ) -> dict[str, Any]:
        with self._lock:
            if self.design is None or not self.design.has_raster or self.design.raster_png_bytes is None:
                raise ValueError("No raster image or PDF loaded.")
            polys = vectorize_raster_contours(
                png_bytes=self.design.raster_png_bytes,
                base_width_mm=self.design.base_width_mm,
                base_height_mm=self.design.base_height_mm,
                threshold=threshold,
                invert=invert,
                simplify_mm=simplify_mm,
            )
            kept = [pl for pl in self.design.polylines if pl.get("layer") != "Vectorized_Contours"]
            next_num = len(kept) + 1
            for offset_i, pl in enumerate(polys):
                pl["id"] = f"EV{next_num + offset_i:04d}"
            self.design.polylines = kept + polys
            self.design.layers = [ly for ly in self.design.layers if ly.get("name") != "Vectorized_Contours"]
            if polys:
                self.design.layers.append(
                    {
                        "name": "Vectorized_Contours",
                        "role": "cut",
                        "color": "#00DCFF",
                        "visible": True,
                        "entity_count": len(polys),
                    }
                )
        return self._notify_change()

    def update_transform(
        self,
        offset_x_mm: float | None = None,
        offset_y_mm: float | None = None,
        delta_x_mm: float | None = None,
        delta_y_mm: float | None = None,
        rotation_deg: float | None = None,
        delta_rotation_deg: float | None = None,
        scale: float | None = None,
        target_width_mm: float | None = None,
        target_height_mm: float | None = None,
        flip_x: bool | None = None,
        flip_y: bool | None = None,
        locked_to_board: bool | None = None,
        confirm_scale: bool = False,
        action: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self.design is None:
                return self.get_state_snapshot()

            if locked_to_board is not None:
                self.transform.locked_to_board = bool(locked_to_board)
                if self.transform.locked_to_board:
                    bx0, by0, _, _ = self._board_bounds_tuple()
                    self.transform.board_rel_x_mm = self.transform.offset_x_mm - bx0
                    self.transform.board_rel_y_mm = self.transform.offset_y_mm - by0

            if not self.design.scale_locked:
                prev_scale = self.transform.scale
                if scale is not None and scale > 0:
                    self.transform.scale = max(0.005, min(float(scale), 500.0))
                    self.design.needs_scale_prompt = False
                elif target_width_mm is not None and target_width_mm > 0:
                    self.transform.scale = max(
                        0.005,
                        min(float(target_width_mm) / max(self.design.base_width_mm, 1e-6), 500.0),
                    )
                    self.design.needs_scale_prompt = False
                elif target_height_mm is not None and target_height_mm > 0:
                    self.transform.scale = max(
                        0.005,
                        min(float(target_height_mm) / max(self.design.base_height_mm, 1e-6), 500.0),
                    )
                    self.design.needs_scale_prompt = False
                if abs(self.transform.scale - prev_scale) > 1e-6:
                    self.completed_regions = []
                    self.reviewing_region_index = None
                    self._live_backup = None
                if confirm_scale:
                    self.design.needs_scale_prompt = False
            else:
                self.transform.scale = 1.0

            if not self.transform.locked_to_board:
                if any(
                    v is not None
                    for v in (offset_x_mm, offset_y_mm, delta_x_mm, delta_y_mm, rotation_deg, delta_rotation_deg, action)
                ):
                    self.last_rescan = None
                if offset_x_mm is not None:
                    self.transform.offset_x_mm = float(offset_x_mm)
                if offset_y_mm is not None:
                    self.transform.offset_y_mm = float(offset_y_mm)
                if delta_x_mm is not None:
                    self.transform.offset_x_mm += float(delta_x_mm)
                if delta_y_mm is not None:
                    self.transform.offset_y_mm += float(delta_y_mm)
                if rotation_deg is not None:
                    rot_val = float(rotation_deg)
                    if self.board_summary:
                        rot_val, _ = snap_rotation_to_board(
                            rot_val,
                            float(self.board_summary.get("angle_deg", 0.0)),
                            self.snap_config,
                        )
                    self.transform.rotation_deg = rot_val % 360.0
                if delta_rotation_deg is not None:
                    rot_val = self.transform.rotation_deg + float(delta_rotation_deg)
                    if self.board_summary:
                        rot_val, _ = snap_rotation_to_board(
                            rot_val,
                            float(self.board_summary.get("angle_deg", 0.0)),
                            self.snap_config,
                        )
                    self.transform.rotation_deg = rot_val % 360.0
                if flip_x is not None:
                    self.transform.flip_x = bool(flip_x)
                if flip_y is not None:
                    self.transform.flip_y = bool(flip_y)

                if action == "center_on_board":
                    self._center_design_on_board_locked()
                elif action == "align_board_angle" and self.board_summary:
                    self.transform.rotation_deg = self.board_summary["angle_deg"]
                    self._center_design_on_board_locked()
                elif action == "reset":
                    self.transform.rotation_deg = 0.0
                    self._center_design_on_board_locked()

        return self._notify_change()

    def update_snap_config(
        self,
        enabled: bool | None = None,
        snap_edges: bool | None = None,
        snap_center: bool | None = None,
        snap_prior_boards: bool | None = None,
        snap_angle: bool | None = None,
        threshold_mm: float | None = None,
        margin_mm: float | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            persist: dict[str, Any] = {}
            if enabled is not None:
                self.snap_config.enabled = bool(enabled)
                persist["snap_enabled"] = self.snap_config.enabled
            if snap_edges is not None:
                self.snap_config.snap_edges = bool(snap_edges)
                persist["snap_edges"] = self.snap_config.snap_edges
            if snap_center is not None:
                self.snap_config.snap_center = bool(snap_center)
                persist["snap_center"] = self.snap_config.snap_center
            if snap_prior_boards is not None:
                self.snap_config.snap_prior_boards = bool(snap_prior_boards)
                persist["snap_prior_boards"] = self.snap_config.snap_prior_boards
            if snap_angle is not None:
                self.snap_config.snap_angle = bool(snap_angle)
                persist["snap_angle"] = self.snap_config.snap_angle
            if threshold_mm is not None:
                self.snap_config.threshold_mm = max(2.0, min(80.0, float(threshold_mm)))
                persist["snap_threshold_mm"] = self.snap_config.threshold_mm
            if margin_mm is not None:
                self.snap_config.margin_mm = max(0.0, min(150.0, float(margin_mm)))
                persist["snap_margin_mm"] = self.snap_config.margin_mm
            if persist:
                self.user_settings = save_user_settings(persist)
        return self._notify_change()

    def set_selected_element(self, elem_id: str | None) -> dict[str, Any]:
        with self._lock:
            self.selected_element_id = elem_id
        return self._notify_change()

    def _push_design_undo_locked(self) -> None:
        if self.design is None:
            return
        self._design_undo_stack.append(
            {
                "polylines": copy.deepcopy(self.design.polylines),
                "layers": copy.deepcopy(self.design.layers),
            }
        )
        if len(self._design_undo_stack) > 30:
            self._design_undo_stack.pop(0)

    def _recount_layers_locked(self) -> None:
        if self.design is None:
            return
        counts: dict[str, int] = {}
        for pl in self.design.polylines:
            counts[pl["layer"]] = counts.get(pl["layer"], 0) + 1
        for pt in self.design.points:
            counts[pt["layer"]] = counts.get(pt["layer"], 0) + 1
        for lb in self.design.labels:
            counts[lb["layer"]] = counts.get(lb["layer"], 0) + 1
        for ly in self.design.layers:
            ly["entity_count"] = counts.get(ly["name"], 0)

    def edit_design_element(
        self,
        elem_id: str,
        action: str = "transform",
        delta_x_mm: float = 0.0,
        delta_y_mm: float = 0.0,
        delta_rotation_deg: float = 0.0,
        scale_factor: float = 1.0,
    ) -> dict[str, Any]:
        with self._lock:
            if self.design is None:
                raise ValueError("No design loaded.")
            target_idx = None
            for idx, pl in enumerate(self.design.polylines):
                if str(pl.get("id") or f"E{idx + 1:04d}") == elem_id:
                    target_idx = idx
                    break
            if target_idx is None:
                raise KeyError(f"Element not found: {elem_id}")

            self._push_design_undo_locked()
            if action == "delete":
                self.design.polylines.pop(target_idx)
                self._recount_layers_locked()
                if self.selected_element_id == elem_id:
                    self.selected_element_id = None
            elif action == "transform":
                pl = self.design.polylines[target_idx]
                pts = pl.get("points") or []
                if len(pts) >= 2:
                    core = (
                        pts[:-1]
                        if (len(pts) > 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-3)
                        else pts
                    )
                    bcx = sum(p[0] for p in core) / len(core)
                    bcy = sum(p[1] for p in core) / len(core)
                    s = effective_scale(self.design, self.transform)
                    rad_inv = math.radians(-self.transform.rotation_deg)
                    cos_i, sin_i = math.cos(rad_inv), math.sin(rad_inv)
                    ux = float(delta_x_mm) * cos_i - float(delta_y_mm) * sin_i
                    uy = float(delta_x_mm) * sin_i + float(delta_y_mm) * cos_i
                    dbx = (-ux if self.transform.flip_x else ux) / max(s, 1e-6)
                    dby = (-uy if self.transform.flip_y else uy) / max(s, 1e-6)
                    flip_parity = bool(self.transform.flip_x) ^ bool(self.transform.flip_y)
                    local_rot = -float(delta_rotation_deg) if flip_parity else float(delta_rotation_deg)
                    rad_r = math.radians(local_rot)
                    cos_r, sin_r = math.cos(rad_r), math.sin(rad_r)
                    sf = max(0.05, min(20.0, float(scale_factor)))
                    new_pts = []
                    for px, py in pts:
                        dx = (px - bcx) * sf
                        dy = (py - bcy) * sf
                        nx = bcx + dx * cos_r - dy * sin_r + dbx
                        ny = bcy + dx * sin_r + dy * cos_r + dby
                        new_pts.append([round(nx, 3), round(ny, 3)])
                    pl["points"] = new_pts
            else:
                self._design_undo_stack.pop()
                raise ValueError(f"Unsupported element action: {action}")
        return self._notify_change()

    def undo_design_edit(self) -> dict[str, Any]:
        with self._lock:
            if self.design is not None and self._design_undo_stack:
                snap_prev = self._design_undo_stack.pop()
                self.design.polylines = snap_prev["polylines"]
                self.design.layers = snap_prev["layers"]
        return self._notify_change()

    # -----------------------------------------------------------------
    # Progressive Nesting, Projector Control & Assembly Cut List
    # -----------------------------------------------------------------

    def _restore_live_backup_locked(self) -> None:
        if self._live_backup is not None:
            self.measurement = copy.deepcopy(self._live_backup["measurement"])
            self.board_summary = extract_board_summary(self.measurement)
            self.transform = DesignTransform(**self._live_backup["transform"])
            self._live_backup = None
        self.reviewing_region_index = None

    def _enter_review_locked(self, region_index: int) -> None:
        if self.reviewing_region_index is None:
            self._live_backup = {
                "measurement": copy.deepcopy(self.measurement),
                "transform": self.transform.to_dict(),
            }
        reg = self.completed_regions[region_index - 1]
        self.reviewing_region_index = region_index
        if reg.measurement_snapshot:
            self.measurement = copy.deepcopy(reg.measurement_snapshot)
            self.board_summary = extract_board_summary(self.measurement)
        if reg.transform_snapshot:
            self.transform = DesignTransform(**reg.transform_snapshot)

    def commit_current_board(self) -> dict[str, Any]:
        with self._lock:
            if self.design is None:
                return self.get_state_snapshot()

            if self.reviewing_region_index is not None:
                if self.reviewing_region_index < len(self.completed_regions):
                    self._enter_review_locked(self.reviewing_region_index + 1)
                else:
                    self._restore_live_backup_locked()
                return self._notify_change()

            s = effective_scale(self.design, self.transform)
            scaled_w = self.design.base_width_mm * s
            scaled_h = self.design.base_height_mm * s
            contours = self.board_summary.get("contours_mm") if self.board_summary else None
            if contours:
                primary_world = contours[0]
            else:
                bx0, by0, bx1, by1 = self._board_bounds_tuple()
                primary_world = [[bx0, by0], [bx1, by0], [bx1, by1], [bx0, by1]]

            poly_design = [
                workspace_to_scaled_design(p[0], p[1], scaled_w, scaled_h, self.transform)
                for p in primary_world
            ]
            board_num = len(self.completed_regions) + 1
            ov = max(0.0, min(self.mosaic.overlap_mm, 120.0))
            fids = compute_board_edge_fiducials(
                board_poly_design_mm=poly_design,
                scaled_w=scaled_w,
                scaled_h=scaled_h,
                completed_regions=self.completed_regions,
                board_number=board_num,
                inset_mm=max(14.0, min(28.0, ov * 0.5)),
            )

            region = CompletedRegion(
                index=board_num,
                board_id=str(self.board_summary.get("timber_id", f"B{board_num}")) if self.board_summary else f"B{board_num}",
                board_length_mm=float(self.board_summary.get("length_mm", 0.0)) if self.board_summary else 0.0,
                board_width_mm=float(self.board_summary.get("width_mm", 0.0)) if self.board_summary else 0.0,
                polygon_design_mm=poly_design,
                fiducials_design_mm=fids,
                transform_snapshot=self.transform.to_dict(),
                measurement_snapshot=copy.deepcopy(self.measurement) if self.measurement else {},
            )
            self.completed_regions.append(region)
            self.last_rescan = None
            self.transform.locked_to_board = False

            off_x, off_y, rot_deg = suggest_next_board_placement(
                design=self.design,
                transform=self.transform,
                board_bounds=self._board_bounds_tuple(),
                completed_regions=self.completed_regions,
                board_contours_mm=contours,
                overlap_mm=self.mosaic.overlap_mm,
            )
            self.transform.offset_x_mm = off_x
            self.transform.offset_y_mm = off_y
            self.transform.rotation_deg = rot_deg

        return self._notify_change()

    def step_back(self) -> dict[str, Any]:
        with self._lock:
            if not self.completed_regions:
                return self.get_state_snapshot()
            if self.reviewing_region_index is None:
                self._enter_review_locked(len(self.completed_regions))
            elif self.reviewing_region_index > 1:
                self._enter_review_locked(self.reviewing_region_index - 1)
        return self._notify_change()

    def auto_nest_current(self) -> dict[str, Any]:
        with self._lock:
            if self.design is None or self.transform.locked_to_board:
                return self.get_state_snapshot()
            contours = self.board_summary.get("contours_mm") if self.board_summary else None
            off_x, off_y, rot_deg = suggest_next_board_placement(
                design=self.design,
                transform=self.transform,
                board_bounds=self._board_bounds_tuple(),
                completed_regions=self.completed_regions,
                board_contours_mm=contours,
                overlap_mm=self.mosaic.overlap_mm,
            )
            self.transform.offset_x_mm = off_x
            self.transform.offset_y_mm = off_y
            self.transform.rotation_deg = rot_deg
        return self._notify_change()

    def toggle_projection(self, blanked: bool | None = None) -> dict[str, Any]:
        with self._lock:
            current = bool(self.projector_display.get("blanked", True))
            self.projector_display["blanked"] = (not current) if blanked is None else bool(blanked)
        return self._notify_change()

    def update_layer(
        self,
        name: str,
        visible: bool | None = None,
        role: str | None = None,
        color: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self.design is None:
                return self.get_state_snapshot()
            for ly in self.design.layers:
                if ly["name"] == name:
                    if visible is not None:
                        ly["visible"] = bool(visible)
                    if role in ("cut", "mill", "points", "reference"):
                        ly["role"] = role
                    if color:
                        ly["color"] = color
                    break
        return self._notify_change()

    def toggle_part_prepared(self, part_id: str | None = None, prepared: bool | None = None, reset: bool = False) -> dict[str, Any]:
        with self._lock:
            if reset:
                self.prepared_part_ids = set()
            elif part_id:
                if prepared is None:
                    if part_id in self.prepared_part_ids:
                        self.prepared_part_ids.remove(part_id)
                    else:
                        self.prepared_part_ids.add(part_id)
                elif prepared:
                    self.prepared_part_ids.add(part_id)
                else:
                    self.prepared_part_ids.discard(part_id)
        return self._notify_change()

    def build_parts_csv(self) -> bytes:
        snap = self.get_state_snapshot()
        parts = snap["mosaic"].get("parts") or {}
        items = parts.get("items") or []
        groups_by_key = {g["key"]: g["count"] for g in (parts.get("groups") or [])}
        lines = [
            "ID,Layer,Group_Qty,Length_OBB_mm,Width_OBB_mm,Angle_deg,AABB_X_mm,AABB_Y_mm,Perimeter_mm,Ready"
        ]
        for it in items:
            gcount = groups_by_key.get(it["group_key"], 1)
            prep_str = "YES" if it.get("prepared") else "NO"
            layer_clean = str(it.get("layer", "")).replace(",", ";")
            lines.append(
                f'{it["id"]},{layer_clean},{gcount},{it["length_mm"]},{it["width_mm"]},'
                f'{it["angle_deg"]},{it["aabb_w_mm"]},{it["aabb_h_mm"]},{it["perimeter_mm"]},{prep_str}'
            )
        return ("\ufeff" + "\n".join(lines) + "\n").encode("utf-8")

    def shutdown(self) -> None:
        """Gracefully disconnect streaming bridge on application exit."""
        try:
            self.stream_bridge.disconnect()
        except Exception:
            pass


WXDesignSession = EWoodXDesignComposer
