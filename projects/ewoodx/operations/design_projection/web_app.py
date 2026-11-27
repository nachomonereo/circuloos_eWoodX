"""
FastAPI backend & WebSocket server for the eWoodX Design-to-Projection Middleware.

Serves:
- Operator Control Interface at `/`
- Dedicated Fullscreen Projector Output View at `/projector`
- REST API for board JSON input, DXF/PDF/Image import, 2D transform/locking,
  poster-style mosaic/tiling control, built-in test scenarios, and eWoodX
  Stream Host integration.
"""

from __future__ import annotations

import asyncio
import copy
import io
import json
import math
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from projects.ewoodx.config.communication import (
    CONTROLLER_STREAM_PORT,
    STREAM_HOST,
)
from projects.ewoodx.config.sensing import (
    TABLE_HEIGHT_MM,
    TABLE_WIDTH_MM,
)
from projects.ewoodx.operations.design_projection.design_parsers import (
    ParsedDesign,
    parse_design_file,
    vectorize_raster_contours,
)
from projects.ewoodx.operations.design_projection.ewoodx_bridge import (
    EWoodXDesignStreamBridge,
    build_ewoodx_projector_payload,
    extract_board_summary,
    load_latest_runtime_measurement,
    normalize_input_board_json,
)
from projects.ewoodx.operations.design_projection.mosaic_engine import (
    CompletedRegion,
    DesignTransform,
    MosaicConfig,
    MosaicEngine,
    compute_board_edge_fiducials,
    effective_scale,
    reanchor_transform_to_moved_board,
    suggest_next_board_offset,
    suggest_next_board_placement,
    workspace_to_scaled_design,
)
from projects.ewoodx.operations.design_projection.sample_scenarios import (
    generate_sample_assembly_dxf,
    generate_sample_blueprint_pdf,
    generate_sample_fitting_dxf,
    generate_sample_mosaic_dxf,
    generate_sample_sketch_png,
    get_builtin_board_scenarios,
    make_custom_board_measurement,
)
from projects.ewoodx.operations.design_projection.sandbox_runtime import (
    EWoodXSandbox,
)


STATIC_DIR = Path(__file__).resolve().parent / "static"


# ---------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------

class CustomBoardRequest(BaseModel):
    length_mm: float = Field(1200.0, gt=50.0, le=5000.0)
    width_mm: float = Field(800.0, gt=50.0, le=5000.0)
    thickness_mm: float = Field(22.0, ge=0.0, le=500.0)
    angle_deg: float = Field(0.0, ge=-180.0, le=180.0)


class TransformUpdateRequest(BaseModel):
    offset_x_mm: float | None = None
    offset_y_mm: float | None = None
    delta_x_mm: float | None = None
    delta_y_mm: float | None = None
    rotation_deg: float | None = None
    delta_rotation_deg: float | None = None
    scale: float | None = None
    target_width_mm: float | None = None
    target_height_mm: float | None = None
    flip_x: bool | None = None
    flip_y: bool | None = None
    locked_to_board: bool | None = None
    confirm_scale: bool | None = None
    action: str | None = None  # center_on_board | align_top_left | align_board_angle | fit_mosaic_origin | reset


class MosaicUpdateRequest(BaseModel):
    mode: str | None = None
    tile_source: str | None = None
    custom_tile_w_mm: float | None = None
    custom_tile_h_mm: float | None = None
    overlap_mm: float | None = None
    margin_mm: float | None = None
    active_tile_index: int | None = None
    step: int | None = None
    show_registration_marks: bool | None = None
    show_tile_border: bool | None = None
    clip_to_board_in_single: bool | None = None
    skip_empty_tiles: bool | None = None


class ProjectorDisplayRequest(BaseModel):
    show_board_contour: bool | None = None
    show_hud: bool | None = None
    blanked: bool | None = None
    mirror_x: bool | None = None
    mirror_y: bool | None = None
    fine_offset_x_mm: float | None = None
    fine_offset_y_mm: float | None = None
    raster_mode: str | None = None
    raster_opacity: float | None = None
    line_width_px: float | None = None


class LayerUpdateRequest(BaseModel):
    name: str
    visible: bool | None = None
    role: str | None = None
    color: str | None = None


class DxfUnitRequest(BaseModel):
    unit: str


class PdfPageRequest(BaseModel):
    page_index: int


class VectorizeRequest(BaseModel):
    threshold: int = Field(160, ge=10, le=245)
    invert: bool = True
    simplify_mm: float = Field(1.2, ge=0.2, le=20.0)


class StreamConnectRequest(BaseModel):
    host: str = STREAM_HOST
    port: int = CONTROLLER_STREAM_PORT


class WorkspaceTableRequest(BaseModel):
    table_width_mm: float = Field(TABLE_WIDTH_MM, gt=200.0, le=6000.0)
    table_height_mm: float = Field(TABLE_HEIGHT_MM, gt=200.0, le=6000.0)


class SandboxNudgeRequest(BaseModel):
    dx_mm: float = 40.0
    dy_mm: float = 0.0
    d_angle_deg: float = 0.0


class SandboxAutoFeedRequest(BaseModel):
    enabled: bool
    mode: str = "jitter"
    interval_s: float = Field(3.0, ge=0.8, le=30.0)


class PartToggleRequest(BaseModel):
    part_id: str | None = None
    prepared: bool | None = None
    reset: bool = False


class RescanBoardRequest(BaseModel):
    dx_mm: float | None = None
    dy_mm: float | None = None
    d_angle_deg: float | None = None
    auto_project: bool = True
    measurement: dict[str, Any] | None = None


def _rigid_transform_points(
    points: list[list[float]],
    dx: float,
    dy: float,
    d_angle_deg: float,
    cx: float,
    cy: float,
) -> list[list[float]]:
    rad = math.radians(d_angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    out = []
    for p in points:
        rx = p[0] - cx
        ry = p[1] - cy
        nx = cx + rx * cos_a - ry * sin_a + dx
        ny = cy + rx * sin_a + ry * cos_a + dy
        out.append([round(nx, 2), round(ny, 2)])
    return out


def _rigid_shift_measurement(
    measurement: dict[str, Any],
    dx_mm: float,
    dy_mm: float,
    d_angle_deg: float,
) -> dict[str, Any]:
    """Return a copy of an eWoodX measurement rigidly translated & rotated on the table."""
    m = copy.deepcopy(measurement)

    def _shift_poly_or_group(val: Any, cx: float, cy: float) -> Any:
        if not val:
            return val
        first = val[0]
        if isinstance(first, (list, tuple)) and len(first) == 2 and isinstance(first[0], (int, float)):
            return _rigid_transform_points(val, dx_mm, dy_mm, d_angle_deg, cx, cy)
        return [_rigid_transform_points(poly, dx_mm, dy_mm, d_angle_deg, cx, cy) for poly in val]

    def _shift_item(item: dict[str, Any]) -> None:
        raw_c = item.get("contour_mm") or item.get("corners_mm") or []
        if not raw_c:
            return
        flat_pts = raw_c if (isinstance(raw_c[0][0], (int, float))) else [pt for poly in raw_c for pt in poly]
        if not flat_pts:
            return
        cx = sum(p[0] for p in flat_pts) / len(flat_pts)
        cy = sum(p[1] for p in flat_pts) / len(flat_pts)
        if item.get("contour_mm"):
            item["contour_mm"] = _shift_poly_or_group(item["contour_mm"], cx, cy)
        if item.get("corners_mm"):
            item["corners_mm"] = _shift_poly_or_group(item["corners_mm"], cx, cy)
        if item.get("holes_mm"):
            item["holes_mm"] = [
                _rigid_transform_points(h, dx_mm, dy_mm, d_angle_deg, cx, cy) for h in item["holes_mm"]
            ]
        for d in item.get("defects") or []:
            if "x_mm" in d and "y_mm" in d:
                shifted = _rigid_transform_points([[d["x_mm"], d["y_mm"]]], dx_mm, dy_mm, d_angle_deg, cx, cy)[0]
                d["x_mm"], d["y_mm"] = shifted[0], shifted[1]

    if isinstance(m.get("timbers"), list):
        for t in m["timbers"]:
            _shift_item(t)
    else:
        _shift_item(m)
    return m


# ---------------------------------------------------------------------
# Session state manager
# ---------------------------------------------------------------------

class DesignProjectorSession:
    """Thread-safe state container coordinating board JSON, design, mosaic, and outputs."""

    def __init__(
        self,
        start_with_test_scenario: str | None = None,
        sandbox: EWoodXSandbox | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.sandbox = sandbox
        self.table_width_mm: float = float(TABLE_WIDTH_MM)
        self.table_height_mm: float = float(TABLE_HEIGHT_MM)

        self.scenarios = get_builtin_board_scenarios()
        self.measurement: dict[str, Any] = normalize_input_board_json(
            self.scenarios["board_1200x800"]["measurement"],
            source_name="Escenario: Tabla 1,20 × 0,80 m",
        )
        self.board_summary: dict[str, Any] = extract_board_summary(self.measurement)

        self.design: ParsedDesign | None = None
        self.transform = DesignTransform()
        self.mosaic = MosaicConfig(mode="progressive")
        self.completed_regions: list[CompletedRegion] = []
        self.reviewing_region_index: int | None = None
        self._live_backup: dict[str, Any] | None = None
        self.prepared_part_ids: set[str] = set()
        self.last_rescan: dict[str, Any] | None = None
        self.projector_display: dict[str, Any] = {
            "show_board_contour": True,
            "show_hud": True,
            "blanked": False,
            "mirror_x": False,
            "mirror_y": False,
            "fine_offset_x_mm": 0.0,
            "fine_offset_y_mm": 0.0,
            "raster_mode": "invert_high_contrast",
            "raster_opacity": 0.9,
            "line_width_px": 2.5,
        }

        self.revision: int = 0
        self._ws_clients: set[WebSocket] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

        self.stream_bridge = EWoodXDesignStreamBridge(
            on_measurement=self._on_live_stream_measurement,
        )

        # Load startup state
        if start_with_test_scenario:
            self.load_full_test_preset(start_with_test_scenario)
        else:
            # Prefer latest runtime measurement if available, else default 1200x800 scenario
            runtime_meas, runtime_path = load_latest_runtime_measurement()
            if runtime_meas is not None:
                self.measurement = runtime_meas
                self.board_summary = extract_board_summary(self.measurement)
            self.revision = 1

    def set_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def _board_bounds_tuple(self) -> tuple[float, float, float, float]:
        b = self.board_summary["bounds"]
        return (b["min_x"], b["min_y"], b["max_x"], b["max_y"])

    def _on_live_stream_measurement(self, prepared: dict[str, Any]) -> None:
        with self._lock:
            self._apply_new_measurement_locked(prepared)
        self._notify_change()

    def _apply_new_measurement_locked(self, prepared: dict[str, Any]) -> None:
        prev_id = str(self.board_summary.get("timber_id", ""))
        old_contours = copy.deepcopy(self.board_summary.get("contours_mm") or [])
        old_bounds = self._board_bounds_tuple()

        self.measurement = prepared
        self.board_summary = extract_board_summary(prepared)
        new_id = str(self.board_summary.get("timber_id", ""))

        # Exit history review when a fresh board is scanned
        if self.reviewing_region_index is not None:
            self.reviewing_region_index = None
            self._live_backup = None

        if self.design is not None and self.transform.locked_to_board:
            # Exact SE(2) rigid-body tracking (translation + rotation) when locked to board!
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
            if abs(delta_info["dx_mm"]) > 0.5 or abs(delta_info["dy_mm"]) > 0.5 or abs(delta_info["d_angle_deg"]) > 0.15:
                self.last_rescan = {**delta_info, "prev_contours_mm": old_contours}
        elif (
            self.design is not None
            and self.mosaic.mode == "progressive"
            and new_id != prev_id
        ):
            self.last_rescan = None
            # Square, minimum-waste auto-nesting for any newly scanned reclaimed board!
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

    def _compute_snapshot_locked(self) -> dict[str, Any]:
        mosaic_result = MosaicEngine.compute(
            design=self.design,
            transform=self.transform,
            board_bounds=self._board_bounds_tuple(),
            table_size_mm=(self.table_width_mm, self.table_height_mm),
            mosaic_cfg=self.mosaic,
            board_contours_mm=self.board_summary.get("contours_mm"),
            completed_regions=self.completed_regions,
            reviewing_region_index=self.reviewing_region_index,
            prepared_part_ids=self.prepared_part_ids,
        )

        # Clamp active_tile_index safely when tile count shrinks
        tiles = mosaic_result["tiles"]
        if tiles and self.mosaic.active_tile_index >= len(tiles):
            self.mosaic.active_tile_index = len(tiles) - 1
            mosaic_result = MosaicEngine.compute(
                design=self.design,
                transform=self.transform,
                board_bounds=self._board_bounds_tuple(),
                table_size_mm=(self.table_width_mm, self.table_height_mm),
                mosaic_cfg=self.mosaic,
                board_contours_mm=self.board_summary.get("contours_mm"),
                completed_regions=self.completed_regions,
                reviewing_region_index=self.reviewing_region_index,
                prepared_part_ids=self.prepared_part_ids,
            )

        ewoodx_payload = build_ewoodx_projector_payload(
            measurement=self.measurement,
            mosaic_result=mosaic_result,
            show_board_contour=bool(self.projector_display.get("show_board_contour", True)),
        )

        return {
            "revision": self.revision,
            "workspace": {
                "table_width_mm": self.table_width_mm,
                "table_height_mm": self.table_height_mm,
            },
            "board": self.board_summary,
            "design": self.design.to_summary_dict() if self.design else None,
            "transform": self.transform.to_dict(),
            "mosaic_config": self.mosaic.to_dict(),
            "mosaic": mosaic_result,
            "projector_display": copy.deepcopy(self.projector_display),
            "stream": self.stream_bridge.status(),
            "sandbox": self.sandbox.status() if self.sandbox is not None else {"enabled": False},
            "rescan": copy.deepcopy(self.last_rescan),
            "ewoodx_payload_stats": {
                "cut_polylines": len(ewoodx_payload["cut_geo"]),
                "mill_polylines": len(ewoodx_payload["mill_geo"]),
                "points": len(ewoodx_payload["points_geo"]),
                "labels": len(ewoodx_payload["labels"]),
                "thickness_mm": ewoodx_payload["thickness_mm"],
            },
        }, ewoodx_payload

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
            if self.stream_bridge.connected and not self.projector_display.get("blanked", False):
                self.stream_bridge.publish_projection(payload)

        # Schedule WebSocket broadcast on event loop
        if self._loop is not None and self._loop.is_running() and self._ws_clients:
            asyncio.run_coroutine_threadsafe(
                self._broadcast_ws(snapshot),
                self._loop,
            )
        return snapshot

    async def _broadcast_ws(self, snapshot: dict[str, Any]) -> None:
        if not self._ws_clients:
            return
        message = json.dumps({"type": "state", "data": snapshot})
        dead: list[WebSocket] = []
        for ws in list(self._ws_clients):
            try:
                await ws.send_text(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._ws_clients.discard(ws)

    def register_ws(self, ws: WebSocket) -> None:
        self._ws_clients.add(ws)

    def unregister_ws(self, ws: WebSocket) -> None:
        self._ws_clients.discard(ws)

    # -----------------------------------------------------------------
    # Board actions
    # -----------------------------------------------------------------

    def set_workspace_table(self, width_mm: float, height_mm: float) -> dict[str, Any]:
        with self._lock:
            self.table_width_mm = float(width_mm)
            self.table_height_mm = float(height_mm)
        return self._notify_change()

    def load_board_scenario(self, scenario_id: str) -> dict[str, Any]:
        if scenario_id not in self.scenarios:
            raise KeyError(f"Escenario no encontrado: {scenario_id}")
        sc = self.scenarios[scenario_id]
        prepared = normalize_input_board_json(sc["measurement"], source_name=f"Escenario: {sc['name']}")
        with self._lock:
            if self.sandbox is not None and scenario_id in self.sandbox.scenarios:
                self.sandbox.current_scenario_id = scenario_id
                self.sandbox.current_measurement = copy.deepcopy(sc["measurement"])
            self._apply_new_measurement_locked(prepared)
        return self._notify_change()

    def set_custom_board(self, req: CustomBoardRequest) -> dict[str, Any]:
        raw = make_custom_board_measurement(
            length_mm=req.length_mm,
            width_mm=req.width_mm,
            thickness_mm=req.thickness_mm,
            angle_deg=req.angle_deg,
            center_x_mm=self.table_width_mm * 0.5,
            center_y_mm=self.table_height_mm * 0.5,
            timber_id=f"CUSTOM-{int(req.length_mm)}x{int(req.width_mm)}",
        )
        prepared = normalize_input_board_json(raw, source_name=f"Manual {int(req.length_mm)}×{int(req.width_mm)} mm")
        with self._lock:
            self._apply_new_measurement_locked(prepared)
        return self._notify_change()

    def load_board_json_bytes(self, raw_bytes: bytes, filename: str) -> dict[str, Any]:
        try:
            raw = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"JSON inválido: {exc}") from exc
        prepared = normalize_input_board_json(raw, source_name=filename)
        with self._lock:
            self._apply_new_measurement_locked(prepared)
        return self._notify_change()

    def load_runtime_board(self) -> tuple[dict[str, Any], str]:
        prepared, path_str = load_latest_runtime_measurement()
        if prepared is None or path_str is None:
            raise FileNotFoundError(
                "No se encontró ningún archivo timber_*_measurement.json en projector_runtime/."
            )
        with self._lock:
            self._apply_new_measurement_locked(prepared)
        return self._notify_change(), path_str

    def rescan_moved_board(self, req: RescanBoardRequest | None = None) -> dict[str, Any]:
        """
        Re-scan an accidentally bumped/moved piece on the workbench, rigidly
        re-anchor the digital drawing (translation + rotation) so every cut line
        stays at the exact same physical millimeter on the timber, and immediately
        re-project onto the board's new table coordinates.
        """
        req = req or RescanBoardRequest()
        with self._lock:
            if self.reviewing_region_index is not None:
                self._restore_live_backup_locked()

            old_contours = copy.deepcopy(self.board_summary.get("contours_mm") or [])
            old_bounds = self._board_bounds_tuple()
            old_b = self.board_summary["bounds"]

            prepared: dict[str, Any] | None = None
            source_mode = "rescan"

            if req.measurement is not None:
                prepared = normalize_input_board_json(req.measurement, source_name="Re-scan JSON")
                source_mode = "payload"
            elif req.dx_mm is not None or req.dy_mm is not None or req.d_angle_deg is not None:
                dx = float(req.dx_mm or 0.0)
                dy = float(req.dy_mm or 0.0)
                dang = float(req.d_angle_deg or 0.0)
                shifted = _rigid_shift_measurement(self.measurement, dx, dy, dang)
                prepared = normalize_input_board_json(shifted, source_name="Re-escanear (movida)")
                if self.sandbox is not None:
                    self.sandbox.current_measurement = copy.deepcopy(shifted)
                source_mode = "simulated"
            else:
                # Try fresh live runtime file if available and actually moved from current board
                runtime_meas, runtime_path = load_latest_runtime_measurement()
                if runtime_meas is not None:
                    rt_sum = extract_board_summary(runtime_meas)
                    rt_b = rt_sum["bounds"]
                    moved_dist = math.hypot(
                        rt_b["center_x"] - old_b["center_x"],
                        rt_b["center_y"] - old_b["center_y"],
                    )
                    ang_diff = abs(((rt_sum["angle_deg"] - self.board_summary["angle_deg"] + 90.0) % 180.0) - 90.0)
                    if moved_dist > 1.0 or ang_diff > 0.25:
                        prepared = runtime_meas
                        source_mode = f"runtime:{runtime_path}"

                if prepared is None:
                    # Offline / Sandbox evaluation fallback: simulate a realistic accidental bump
                    # safely inside the calibrated table bounds so operator can verify rigid tracking!
                    room_right = self.table_width_mm - 35.0 - old_b["max_x"]
                    room_left = old_b["min_x"] - 35.0
                    room_down = self.table_height_mm - 35.0 - old_b["max_y"]
                    room_up = old_b["min_y"] - 35.0

                    dx = min(90.0, max(25.0, room_right * 0.7)) if room_right >= room_left else -min(90.0, max(25.0, room_left * 0.7))
                    dy = -min(45.0, max(15.0, room_up * 0.65)) if room_up >= room_down else min(45.0, max(15.0, room_down * 0.65))
                    dang = 4.2 if self.board_summary["angle_deg"] <= 8.0 else -4.2

                    shifted = _rigid_shift_measurement(self.measurement, dx, dy, dang)
                    prepared = normalize_input_board_json(shifted, source_name="Re-escanear (simulado)")
                    if self.sandbox is not None:
                        self.sandbox.current_measurement = copy.deepcopy(shifted)
                    source_mode = "simulated"

            self.measurement = prepared
            self.board_summary = extract_board_summary(prepared)
            new_contours = self.board_summary.get("contours_mm") or []
            new_bounds = self._board_bounds_tuple()

            delta_info: dict[str, Any] = {
                "dx_mm": 0.0,
                "dy_mm": 0.0,
                "d_angle_deg": 0.0,
                "prev_center_mm": [old_b["center_x"], old_b["center_y"]],
                "new_center_mm": [self.board_summary["bounds"]["center_x"], self.board_summary["bounds"]["center_y"]],
                "size_diff_mm": 0.0,
                "size_match": True,
                "source_mode": source_mode,
                "prev_contours_mm": old_contours,
            }

            if self.design is not None:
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

            if req.auto_project:
                self.projector_display["blanked"] = False

        snap = self._notify_change()
        # Explicitly publish re-anchored projection payload over EWoodXStreamHost if connected
        stream_sent = False
        if req.auto_project:
            with self._lock:
                if self.stream_bridge.connected:
                    stream_sent = self.stream_bridge.publish_projection(self.get_ewoodx_payload())
        return {
            "rescanned": True,
            "stream_sent": stream_sent,
            "rescan": delta_info,
            "state": snap,
        }

    # -----------------------------------------------------------------
    # Design actions
    # -----------------------------------------------------------------

    def _center_design_on_board_locked(self) -> None:
        if self.design is None:
            return
        b = self.board_summary["bounds"]
        s = effective_scale(self.design, self.transform)
        sw = self.design.base_width_mm * s
        sh = self.design.base_height_mm * s
        self.transform.offset_x_mm = b["center_x"] - sw * 0.5
        self.transform.offset_y_mm = b["center_y"] - sh * 0.5
        if self.transform.locked_to_board:
            self.transform.board_rel_x_mm = self.transform.offset_x_mm - b["min_x"]
            self.transform.board_rel_y_mm = self.transform.offset_y_mm - b["min_y"]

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
        if self.transform.locked_to_board:
            b = self.board_summary["bounds"]
            self.transform.board_rel_x_mm = self.transform.offset_x_mm - b["min_x"]
            self.transform.board_rel_y_mm = self.transform.offset_y_mm - b["min_y"]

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
        with self._lock:
            self.design = parsed
            self.transform = DesignTransform(scale=1.0, locked_to_board=False)
            self.mosaic.active_tile_index = 0
            self.completed_regions = []
            self.reviewing_region_index = None
            self._live_backup = None
            self.prepared_part_ids = set()
            self.last_rescan = None

            # Center fitting designs on the board; align oversized designs cleanly to top-left
            b = self.board_summary["bounds"]
            exceeds = (
                parsed.base_width_mm > b["width_mm"] + 1.0
                or parsed.base_height_mm > b["height_mm"] + 1.0
            )
            if self.mosaic.mode == "progressive":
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
            elif auto_mosaic_if_large and exceeds:
                self.mosaic.mode = "mosaic"
                self._fit_mosaic_origin_locked()
            elif exceeds and self.mosaic.mode == "mosaic":
                self._fit_mosaic_origin_locked()
            else:
                if auto_mosaic_if_large and not exceeds:
                    self.mosaic.mode = "single"
                self._center_design_on_board_locked()

        return self._notify_change()

    def load_sample_design(self, sample_id: str) -> dict[str, Any]:
        if sample_id == "panel_fit_dxf":
            return self.load_design_bytes(
                generate_sample_fitting_dxf(),
                "ejemplo_panel_960x620mm.dxf",
                auto_mosaic_if_large=True,
            )
        if sample_id == "mosaic_large_dxf":
            return self.load_design_bytes(
                generate_sample_mosaic_dxf(),
                "ejemplo_mesa_mosaico_2200x1300mm.dxf",
                auto_mosaic_if_large=True,
            )
        if sample_id == "blueprint_pdf":
            return self.load_design_bytes(
                generate_sample_blueprint_pdf(),
                "ejemplo_plano_escala_1a5.pdf",
                auto_mosaic_if_large=False,
            )
        if sample_id == "sketch_png":
            return self.load_design_bytes(
                generate_sample_sketch_png(),
                "ejemplo_plantilla_imagen.png",
                auto_mosaic_if_large=False,
            )
        if sample_id == "assembly_frame_dxf":
            return self.load_design_bytes(
                generate_sample_assembly_dxf(),
                "ejemplo_ensamblaje_bastidor_1600x900mm.dxf",
                auto_mosaic_if_large=False,
            )
        raise KeyError(f"Diseño de prueba no encontrado: {sample_id}")

    def load_full_test_preset(self, preset_id: str) -> dict[str, Any]:
        """One-click end-to-end test presets combining board JSON + design + mode."""
        if preset_id == "progressive_demo":
            self.load_board_scenario("board_1200x800")
            self.mosaic.mode = "progressive"
            self.mosaic.tile_source = "board"
            self.mosaic.overlap_mm = 0.0
            self.mosaic.show_registration_marks = True
            self.load_sample_design("mosaic_large_dxf")
            # Stamp Board #1 (1200x800) so user immediately sees hatched completed region #1,
            # then scan a DIFFERENT reclaimed board (#2: 1100x800 rotated 5.5 deg) auto-squared & nested!
            self.commit_current_board()
            return self.load_board_scenario("board_1100x800_angled")
        if preset_id == "fit_dxf":
            self.load_board_scenario("board_1200x800")
            self.mosaic.mode = "single"
            self.mosaic.tile_source = "board"
            return self.load_sample_design("panel_fit_dxf")
        if preset_id == "mosaic_2x2":
            self.load_board_scenario("board_1200x800")
            self.mosaic.mode = "mosaic"
            self.mosaic.tile_source = "board"
            self.mosaic.overlap_mm = 50.0
            self.mosaic.show_registration_marks = True
            return self.load_sample_design("mosaic_large_dxf")
        if preset_id == "pdf_scale":
            self.load_board_scenario("board_1200x800")
            self.mosaic.mode = "progressive"
            return self.load_sample_design("blueprint_pdf")
        if preset_id == "angled_board":
            self.load_board_scenario("board_1100x800_angled")
            self.mosaic.mode = "single"
            self.load_sample_design("panel_fit_dxf")
            return self.update_transform(TransformUpdateRequest(action="align_board_angle"))
        raise KeyError(f"Preset de prueba desconocido: {preset_id}")

    def set_dxf_units(self, unit: str) -> dict[str, Any]:
        with self._lock:
            if self.design is None or self.design.file_format != "dxf" or self.design.raw_bytes is None:
                raise ValueError("Solo se pueden cambiar las unidades de origen en un diseño DXF cargado.")
            raw = self.design.raw_bytes
            fname = self.design.filename
        return self.load_design_bytes(raw, fname, unit_override=unit)

    def set_pdf_page(self, page_index: int) -> dict[str, Any]:
        with self._lock:
            if self.design is None or self.design.file_format != "pdf" or self.design.raw_bytes is None:
                raise ValueError("No hay un archivo PDF cargado.")
            raw = self.design.raw_bytes
            fname = self.design.filename
            prev_scale = self.transform.scale
        snap = self.load_design_bytes(raw, fname, pdf_page_index=page_index)
        with self._lock:
            self.transform.scale = prev_scale
            if self.design:
                self.design.needs_scale_prompt = False
        return self._notify_change()

    def vectorize_current_raster(self, req: VectorizeRequest) -> dict[str, Any]:
        with self._lock:
            if self.design is None or not self.design.has_raster or self.design.raster_png_bytes is None:
                raise ValueError("No hay ninguna imagen o PDF rasterizado cargado.")
            polys = vectorize_raster_contours(
                png_bytes=self.design.raster_png_bytes,
                base_width_mm=self.design.base_width_mm,
                base_height_mm=self.design.base_height_mm,
                threshold=req.threshold,
                invert=req.invert,
                simplify_mm=req.simplify_mm,
            )
            # Replace previous vectorized contours while keeping native PDF vectors if any
            self.design.polylines = [
                pl for pl in self.design.polylines if pl.get("layer") != "Vectorized_Contours"
            ] + polys
            self.design.layers = [
                ly for ly in self.design.layers if ly.get("name") != "Vectorized_Contours"
            ]
            if polys:
                self.design.layers.append({
                    "name": "Vectorized_Contours",
                    "role": "cut",
                    "color": "#00DCFF",
                    "visible": True,
                    "entity_count": len(polys),
                })
        return self._notify_change()

    def clear_design(self) -> dict[str, Any]:
        with self._lock:
            self.design = None
            self.transform = DesignTransform()
            self.mosaic.active_tile_index = 0
            self.completed_regions = []
            self.reviewing_region_index = None
            self._live_backup = None
            self.prepared_part_ids = set()
            self.last_rescan = None
        return self._notify_change()

    # -----------------------------------------------------------------
    # Progressive Reclaimed-Timber Nesting Actions (Next / Back / Undo)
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
        """Stamp the currently scanned board footprint as DONE and auto-nest next area."""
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
            contours = self.board_summary.get("contours_mm") or []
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
                board_id=str(self.board_summary.get("timber_id", f"B{board_num}")),
                board_length_mm=float(self.board_summary.get("length_mm", 0.0)),
                board_width_mm=float(self.board_summary.get("width_mm", 0.0)),
                polygon_design_mm=poly_design,
                fiducials_design_mm=fids,
                transform_snapshot=self.transform.to_dict(),
                measurement_snapshot=copy.deepcopy(self.measurement),
            )
            self.completed_regions.append(region)
            self.last_rescan = None

            # Unlock & auto-position onto next remaining uncovered zone of the drawing!
            self.transform.locked_to_board = False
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

        return self._notify_change()

    def step_next(self) -> dict[str, Any]:
        with self._lock:
            mode = self.mosaic.mode
        if mode == "progressive":
            return self.commit_current_board()
        return self.update_mosaic(MosaicUpdateRequest(step=1))

    def step_back(self) -> dict[str, Any]:
        with self._lock:
            if self.mosaic.mode != "progressive":
                pass
            elif not self.completed_regions:
                return self.get_state_snapshot()
            elif self.reviewing_region_index is None:
                self._enter_review_locked(len(self.completed_regions))
                return self._notify_change()
            elif self.reviewing_region_index > 1:
                self._enter_review_locked(self.reviewing_region_index - 1)
                return self._notify_change()
            else:
                return self.get_state_snapshot()
        return self.update_mosaic(MosaicUpdateRequest(step=-1))

    def undo_last_region(self) -> dict[str, Any]:
        with self._lock:
            if self.reviewing_region_index is not None:
                self._restore_live_backup_locked()
            if self.completed_regions:
                removed = self.completed_regions.pop()
                if removed.transform_snapshot:
                    self.transform = DesignTransform(**removed.transform_snapshot)
                    self.transform.locked_to_board = False
        return self._notify_change()

    def reset_regions(self) -> dict[str, Any]:
        with self._lock:
            if self.reviewing_region_index is not None:
                self._restore_live_backup_locked()
            self.completed_regions = []
            if self.design is not None:
                if self.mosaic.mode == "progressive":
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
                    self._fit_mosaic_origin_locked()
        return self._notify_change()

    def auto_nest_current(self) -> dict[str, Any]:
        with self._lock:
            if self.design is None or self.transform.locked_to_board:
                return self.get_state_snapshot()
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
        return self._notify_change()

    def toggle_part_prepared(self, req: PartToggleRequest) -> dict[str, Any]:
        with self._lock:
            if req.reset:
                self.prepared_part_ids = set()
            elif req.part_id:
                if req.prepared is None:
                    if req.part_id in self.prepared_part_ids:
                        self.prepared_part_ids.remove(req.part_id)
                    else:
                        self.prepared_part_ids.add(req.part_id)
                elif req.prepared:
                    self.prepared_part_ids.add(req.part_id)
                else:
                    self.prepared_part_ids.discard(req.part_id)
        return self._notify_change()

    def build_parts_csv(self) -> bytes:
        snap = self.get_state_snapshot()
        parts = snap["mosaic"].get("parts") or {}
        items = parts.get("items") or []
        groups_by_key = {g["key"]: g["count"] for g in (parts.get("groups") or [])}
        lines = [
            "ID,Capa,Grupo_Cantidad,Largo_OBB_mm,Ancho_OBB_mm,Angulo_deg,AABB_X_mm,AABB_Y_mm,Perimetro_mm,Preparada"
        ]
        for it in items:
            gcount = groups_by_key.get(it["group_key"], 1)
            prep_str = "SI" if it.get("prepared") else "NO"
            layer_clean = str(it.get("layer", "")).replace(",", ";")
            lines.append(
                f'{it["id"]},{layer_clean},{gcount},{it["length_mm"]},{it["width_mm"]},'
                f'{it["angle_deg"]},{it["aabb_w_mm"]},{it["aabb_h_mm"]},{it["perimeter_mm"]},{prep_str}'
            )
        return ("\ufeff" + "\n".join(lines) + "\n").encode("utf-8")

    def update_layer(self, req: LayerUpdateRequest) -> dict[str, Any]:
        with self._lock:
            if self.design is None:
                raise ValueError("No hay diseño cargado.")
            for layer in self.design.layers:
                if layer["name"] == req.name:
                    if req.visible is not None:
                        layer["visible"] = bool(req.visible)
                    if req.role in ("cut", "mill", "points", "reference"):
                        layer["role"] = req.role
                    if req.color:
                        layer["color"] = req.color
                    break
        return self._notify_change()

    # -----------------------------------------------------------------
    # Transform & Locking actions
    # -----------------------------------------------------------------

    def update_transform(self, req: TransformUpdateRequest) -> dict[str, Any]:
        with self._lock:
            if self.design is None:
                return self.get_state_snapshot()

            # Allow toggling lock first
            if req.locked_to_board is not None:
                self.transform.locked_to_board = bool(req.locked_to_board)
                if self.transform.locked_to_board:
                    b = self.board_summary["bounds"]
                    self.transform.board_rel_x_mm = self.transform.offset_x_mm - b["min_x"]
                    self.transform.board_rel_y_mm = self.transform.offset_y_mm - b["min_y"]

            # Scale changes are STRICTLY FORBIDDEN for DXF (scale_locked=True)
            if not self.design.scale_locked:
                prev_scale = self.transform.scale
                if req.scale is not None and req.scale > 0:
                    self.transform.scale = max(0.005, min(float(req.scale), 500.0))
                    self.design.needs_scale_prompt = False
                elif req.target_width_mm is not None and req.target_width_mm > 0:
                    self.transform.scale = max(
                        0.005,
                        min(float(req.target_width_mm) / max(self.design.base_width_mm, 1e-6), 500.0),
                    )
                    self.design.needs_scale_prompt = False
                elif req.target_height_mm is not None and req.target_height_mm > 0:
                    self.transform.scale = max(
                        0.005,
                        min(float(req.target_height_mm) / max(self.design.base_height_mm, 1e-6), 500.0),
                    )
                    self.design.needs_scale_prompt = False
                if abs(self.transform.scale - prev_scale) > 1e-6:
                    self.completed_regions = []
                    self.reviewing_region_index = None
                    self._live_backup = None
                if req.confirm_scale:
                    self.design.needs_scale_prompt = False
            else:
                self.transform.scale = 1.0

            # Position/rotation edits only allowed when NOT locked to board
            if not self.transform.locked_to_board:
                if any(
                    v is not None
                    for v in (
                        req.offset_x_mm,
                        req.offset_y_mm,
                        req.delta_x_mm,
                        req.delta_y_mm,
                        req.rotation_deg,
                        req.delta_rotation_deg,
                        req.action,
                    )
                ):
                    self.last_rescan = None
                if req.offset_x_mm is not None:
                    self.transform.offset_x_mm = float(req.offset_x_mm)
                if req.offset_y_mm is not None:
                    self.transform.offset_y_mm = float(req.offset_y_mm)
                if req.delta_x_mm is not None:
                    self.transform.offset_x_mm += float(req.delta_x_mm)
                if req.delta_y_mm is not None:
                    self.transform.offset_y_mm += float(req.delta_y_mm)
                if req.rotation_deg is not None:
                    self.transform.rotation_deg = float(req.rotation_deg) % 360.0
                if req.delta_rotation_deg is not None:
                    self.transform.rotation_deg = (self.transform.rotation_deg + float(req.delta_rotation_deg)) % 360.0
                if req.flip_x is not None:
                    self.transform.flip_x = bool(req.flip_x)
                if req.flip_y is not None:
                    self.transform.flip_y = bool(req.flip_y)

                if req.action == "center_on_board":
                    self._center_design_on_board_locked()
                elif req.action == "align_top_left":
                    b = self.board_summary["bounds"]
                    self.transform.offset_x_mm = b["min_x"] + self.mosaic.margin_mm
                    self.transform.offset_y_mm = b["min_y"] + self.mosaic.margin_mm
                elif req.action == "align_board_angle":
                    self.transform.rotation_deg = self.board_summary["angle_deg"]
                    self._center_design_on_board_locked()
                elif req.action == "fit_mosaic_origin":
                    self._fit_mosaic_origin_locked()
                elif req.action == "reset":
                    self.transform.rotation_deg = 0.0
                    self.transform.flip_x = False
                    self.transform.flip_y = False
                    if not self.design.scale_locked:
                        self.transform.scale = 1.0
                    self._center_design_on_board_locked()

        return self._notify_change()

    # -----------------------------------------------------------------
    # Mosaic & Projector Display actions
    # -----------------------------------------------------------------

    def update_mosaic(self, req: MosaicUpdateRequest) -> dict[str, Any]:
        with self._lock:
            prev_mode = self.mosaic.mode
            if req.mode in ("progressive", "single", "mosaic"):
                self.mosaic.mode = req.mode
            if req.tile_source in ("board", "table", "custom"):
                self.mosaic.tile_source = req.tile_source
            if req.custom_tile_w_mm is not None:
                self.mosaic.custom_tile_w_mm = max(50.0, float(req.custom_tile_w_mm))
            if req.custom_tile_h_mm is not None:
                self.mosaic.custom_tile_h_mm = max(50.0, float(req.custom_tile_h_mm))
            if req.overlap_mm is not None:
                self.mosaic.overlap_mm = max(0.0, min(500.0, float(req.overlap_mm)))
            if req.margin_mm is not None:
                self.mosaic.margin_mm = max(0.0, min(300.0, float(req.margin_mm)))
            if req.show_registration_marks is not None:
                self.mosaic.show_registration_marks = bool(req.show_registration_marks)
            if req.show_tile_border is not None:
                self.mosaic.show_tile_border = bool(req.show_tile_border)
            if req.clip_to_board_in_single is not None:
                self.mosaic.clip_to_board_in_single = bool(req.clip_to_board_in_single)
            if req.skip_empty_tiles is not None:
                self.mosaic.skip_empty_tiles = bool(req.skip_empty_tiles)

            # When entering mosaic mode cleanly, reset to tile 0
            if prev_mode != "mosaic" and self.mosaic.mode == "mosaic":
                self.mosaic.active_tile_index = 0

            if req.active_tile_index is not None:
                self.mosaic.active_tile_index = max(0, int(req.active_tile_index))
            elif req.step is not None:
                # Step wraps cleanly across available tiles
                snapshot, _ = self._compute_snapshot_locked()
                total = max(1, len(snapshot["mosaic"]["tiles"]))
                self.mosaic.active_tile_index = (self.mosaic.active_tile_index + int(req.step)) % total

        return self._notify_change()

    def update_projector_display(self, req: ProjectorDisplayRequest) -> dict[str, Any]:
        with self._lock:
            for field_name in (
                "show_board_contour",
                "show_hud",
                "blanked",
                "mirror_x",
                "mirror_y",
                "fine_offset_x_mm",
                "fine_offset_y_mm",
                "raster_mode",
                "raster_opacity",
                "line_width_px",
            ):
                val = getattr(req, field_name)
                if val is not None:
                    self.projector_display[field_name] = val
        return self._notify_change()

    def get_processed_raster_png(self, mode: str = "original") -> bytes:
        with self._lock:
            if self.design is None or not self.design.has_raster or self.design.raster_png_bytes is None:
                raise FileNotFoundError("No hay imagen rasterizada disponible.")
            raw_png = self.design.raster_png_bytes

        if mode == "original":
            return raw_png

        arr = np.frombuffer(raw_png, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
        if img is None:
            return raw_png

        if img.ndim == 2:
            gray = img
        elif img.shape[2] == 4:
            # Composite transparent background over white before inverting
            alpha = img[:, :, 3:4].astype(np.float32) / 255.0
            bgr = img[:, :, :3].astype(np.float32)
            comp = (bgr * alpha + 255.0 * (1.0 - alpha)).astype(np.uint8)
            gray = cv2.cvtColor(comp, cv2.COLOR_BGR2GRAY)
        else:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

        if mode == "binary_white":
            _, mask = cv2.threshold(gray, 185, 255, cv2.THRESH_BINARY_INV)
            out = np.zeros((gray.shape[0], gray.shape[1], 4), dtype=np.uint8)
            out[:, :, 0] = 255
            out[:, :, 1] = 255
            out[:, :, 2] = 255
            out[:, :, 3] = mask
        else:
            # invert_high_contrast: dark lines on light paper become luminous white/cyan on black
            inv = 255 - gray
            inv = np.clip((inv.astype(np.float32) - 25.0) * 1.45, 0, 255).astype(np.uint8)
            out = np.zeros((gray.shape[0], gray.shape[1], 4), dtype=np.uint8)
            out[:, :, 0] = inv
            out[:, :, 1] = inv
            out[:, :, 2] = inv
            out[:, :, 3] = inv

        ok, encoded = cv2.imencode(".png", out)
        return encoded.tobytes() if ok else raw_png


# ---------------------------------------------------------------------
# FastAPI application factory
# ---------------------------------------------------------------------

def create_app(
    start_with_test_scenario: str | None = None,
    enable_sandbox: bool = False,
) -> FastAPI:
    app = FastAPI(
        title="eWoodX Design-to-Projection Middleware",
        version="1.0.0",
    )
    sandbox: EWoodXSandbox | None = EWoodXSandbox() if enable_sandbox else None
    if sandbox is not None:
        sandbox.start()
        if start_with_test_scenario is None:
            start_with_test_scenario = "progressive_demo"

    session = DesignProjectorSession(
        start_with_test_scenario=start_with_test_scenario,
        sandbox=sandbox,
    )
    app.state.session = session
    app.state.sandbox = sandbox

    if sandbox is not None:
        # Auto-connect middleware to the local sandbox EWoodXStreamHost
        session.stream_bridge.connect(
            host=sandbox.host_addr,
            port=sandbox.controller_port,
        )
        session.stream_bridge.publish_projection(session.get_ewoodx_payload())

    @app.on_event("startup")
    async def _on_startup() -> None:
        session.set_event_loop(asyncio.get_running_loop())

    @app.on_event("shutdown")
    async def _on_shutdown() -> None:
        session.stream_bridge.disconnect()
        if sandbox is not None:
            sandbox.stop()

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    async def index_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/projector")
    async def projector_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "projector.html")

    @app.get("/api/state")
    async def get_state() -> JSONResponse:
        return JSONResponse(session.get_state_snapshot())

    @app.get("/api/scenarios")
    async def list_scenarios() -> JSONResponse:
        boards = [
            {"id": sc["id"], "name": sc["name"], "description": sc["description"]}
            for sc in session.scenarios.values()
        ]
        designs = [
            {
                "id": "panel_fit_dxf",
                "name": "DXF 1:1 — Panel mueble (960 × 620 mm)",
                "description": "Cabe en la tabla 1,20 × 0,80 m. Incluye capas CUT, MILL y DRILL.",
            },
            {
                "id": "mosaic_large_dxf",
                "name": "DXF 1:1 — Mesa curva grande (2200 × 1300 mm)",
                "description": "Supera la tabla para probar el Mosaico 2×2 con marcas de registro.",
            },
            {
                "id": "blueprint_pdf",
                "name": "PDF — Plano técnico A4 (escala 1:5 o 1:1)",
                "description": "Permite proyectar a 1:1 real o aplicar factor de escala.",
            },
            {
                "id": "sketch_png",
                "name": "IMG — Plantilla carpintería (PNG escalable)",
                "description": "Imagen sin escala física que solicita ancho/alto real en mm.",
            },
        ]
        presets = [
            {
                "id": "progressive_demo",
                "name": "Nesting Progresivo — Tablas distintas (Recomendado)",
                "description": "Tabla #1 (1200×800) completada + Tabla #2 (1100×800 5.5°) auto-anidada.",
            },
            {
                "id": "mosaic_2x2",
                "name": "Escenario Mosaico 2×2 (Recomendado)",
                "description": "Tabla 1,20 × 0,80 m + DXF 1:1 de 2,20 × 1,30 m dividido en 4 baldosas.",
            },
            {
                "id": "fit_dxf",
                "name": "Escenario Encaje Directo DXF 1:1",
                "description": "Tabla 1,20 × 0,80 m + Panel DXF 960 × 620 mm para panear y fijar.",
            },
            {
                "id": "angled_board",
                "name": "Escenario Tabla Inclinada 1,10 × 0,80 m",
                "description": "Tabla con rotación 5.5°, agujero y nudos + alineación automática.",
            },
            {
                "id": "pdf_scale",
                "name": "Escenario Plano PDF con Escala",
                "description": "Tabla 1,20 × 0,80 m + PDF A4 que solicita factor de escala.",
            },
        ]
        return JSONResponse({"boards": boards, "designs": designs, "presets": presets})

    @app.post("/api/workspace/table")
    async def set_workspace_table(req: WorkspaceTableRequest) -> JSONResponse:
        return JSONResponse(session.set_workspace_table(req.table_width_mm, req.table_height_mm))

    @app.post("/api/preset/{preset_id}")
    async def run_test_preset(preset_id: str) -> JSONResponse:
        try:
            return JSONResponse(session.load_full_test_preset(preset_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/board/scenario/{scenario_id}")
    async def load_board_scenario(scenario_id: str) -> JSONResponse:
        try:
            return JSONResponse(session.load_board_scenario(scenario_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/board/custom")
    async def set_custom_board(req: CustomBoardRequest) -> JSONResponse:
        return JSONResponse(session.set_custom_board(req))

    @app.post("/api/board/upload")
    async def upload_board_json(file: UploadFile = File(...)) -> JSONResponse:
        raw = await file.read()
        try:
            return JSONResponse(session.load_board_json_bytes(raw, file.filename or "board.json"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/board/load-runtime")
    async def load_runtime_board() -> JSONResponse:
        try:
            snap, path_str = session.load_runtime_board()
            return JSONResponse({"state": snap, "loaded_path": path_str})
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/design/upload")
    async def upload_design(
        file: UploadFile = File(...),
        unit_override: str | None = Form(None),
    ) -> JSONResponse:
        raw = await file.read()
        try:
            return JSONResponse(
                session.load_design_bytes(
                    raw_bytes=raw,
                    filename=file.filename or "design.dxf",
                    unit_override=unit_override,
                    auto_mosaic_if_large=True,
                )
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/design/sample/{sample_id}")
    async def load_sample_design(sample_id: str) -> JSONResponse:
        try:
            return JSONResponse(session.load_sample_design(sample_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/design/dxf-units")
    async def set_dxf_units(req: DxfUnitRequest) -> JSONResponse:
        try:
            return JSONResponse(session.set_dxf_units(req.unit))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/design/pdf-page")
    async def set_pdf_page(req: PdfPageRequest) -> JSONResponse:
        try:
            return JSONResponse(session.set_pdf_page(req.page_index))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/design/vectorize")
    async def vectorize_raster(req: VectorizeRequest) -> JSONResponse:
        try:
            return JSONResponse(session.vectorize_current_raster(req))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/design/clear")
    async def clear_design() -> JSONResponse:
        return JSONResponse(session.clear_design())

    @app.post("/api/design/layer")
    async def update_layer(req: LayerUpdateRequest) -> JSONResponse:
        try:
            return JSONResponse(session.update_layer(req))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/design/raster")
    async def get_design_raster(mode: str = Query("original")) -> Response:
        try:
            png = session.get_processed_raster_png(mode=mode)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/api/transform")
    async def update_transform(req: TransformUpdateRequest) -> JSONResponse:
        return JSONResponse(session.update_transform(req))

    @app.post("/api/mosaic")
    async def update_mosaic(req: MosaicUpdateRequest) -> JSONResponse:
        return JSONResponse(session.update_mosaic(req))

    @app.post("/api/projector/display")
    async def update_projector_display(req: ProjectorDisplayRequest) -> JSONResponse:
        return JSONResponse(session.update_projector_display(req))

    @app.post("/api/stream/connect")
    async def connect_stream(req: StreamConnectRequest) -> JSONResponse:
        status = session.stream_bridge.connect(host=req.host, port=req.port)
        # Immediately publish current frame if connected
        if status["connected"]:
            session.stream_bridge.publish_projection(session.get_ewoodx_payload())
        snap = session._notify_change()
        return JSONResponse({"stream": status, "state": snap})

    @app.post("/api/stream/disconnect")
    async def disconnect_stream() -> JSONResponse:
        status = session.stream_bridge.disconnect()
        snap = session._notify_change()
        return JSONResponse({"stream": status, "state": snap})

    @app.get("/api/export/projector-json")
    async def export_projector_json() -> Response:
        payload = session.get_ewoodx_payload()
        data = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
        return Response(
            content=data,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="ewoodx_projector_payload.json"'},
        )

    @app.get("/api/export/board-json")
    async def export_board_json() -> Response:
        with session._lock:
            data = json.dumps(session.measurement, indent=2, ensure_ascii=False).encode("utf-8")
        return Response(
            content=data,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="timber_measurement.json"'},
        )

    @app.post("/api/parts/toggle")
    async def toggle_part(req: PartToggleRequest) -> JSONResponse:
        return JSONResponse(session.toggle_part_prepared(req))

    @app.get("/api/export/parts-csv")
    async def export_parts_csv() -> Response:
        csv_bytes = session.build_parts_csv()
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="ewoodx_lista_piezas.csv"'},
        )

    # -----------------------------------------------------------------
    # Sandbox Simulator Endpoints (active only when enable_sandbox=True)
    # -----------------------------------------------------------------

    @app.get("/api/sandbox/status")
    async def sandbox_status() -> JSONResponse:
        if sandbox is None:
            return JSONResponse({"enabled": False})
        return JSONResponse(sandbox.status())

    @app.post("/api/sandbox/emit/{scenario_id}")
    async def sandbox_emit_scenario(scenario_id: str) -> JSONResponse:
        if sandbox is None:
            raise HTTPException(status_code=400, detail="El modo Sandbox no está activo.")
        try:
            st = sandbox.emit_scenario(scenario_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await asyncio.sleep(0.08)
        snap = session._notify_change()
        return JSONResponse({"sandbox": st, "state": snap})

    @app.post("/api/sandbox/nudge-board")
    async def sandbox_nudge_board(req: SandboxNudgeRequest) -> JSONResponse:
        if sandbox is None:
            raise HTTPException(status_code=400, detail="El modo Sandbox no está activo.")
        st = sandbox.nudge_current_board(
            dx_mm=req.dx_mm,
            dy_mm=req.dy_mm,
            d_angle_deg=req.d_angle_deg,
        )
        await asyncio.sleep(0.08)
        snap = session._notify_change()
        return JSONResponse({"sandbox": st, "state": snap})

    @app.post("/api/sandbox/auto-feed")
    async def sandbox_auto_feed(req: SandboxAutoFeedRequest) -> JSONResponse:
        if sandbox is None:
            raise HTTPException(status_code=400, detail="El modo Sandbox no está activo.")
        st = sandbox.set_auto_feed(
            enabled=req.enabled,
            mode=req.mode,
            interval_s=req.interval_s,
        )
        snap = session._notify_change()
        return JSONResponse({"sandbox": st, "state": snap})

    @app.post("/api/scan")
    async def quick_scan() -> JSONResponse:
        """
        One-click Scan action:
        - In Sandbox mode: captures the next simulated board JSON over TCP StreamHost.
        - In Normal mode: loads latest projector_runtime measurement (or cycles sample board).
        """
        if sandbox is not None:
            order = sandbox.scenario_order
            try:
                idx = order.index(sandbox.current_scenario_id)
            except ValueError:
                idx = -1
            next_id = order[(idx + 1) % len(order)]
            st = sandbox.emit_scenario(next_id)
            await asyncio.sleep(0.08)
            snap = session._notify_change()
            return JSONResponse({"mode": "sandbox", "scenario": next_id, "sandbox": st, "state": snap})

        try:
            snap, path_str = session.load_runtime_board()
            return JSONResponse({"mode": "runtime", "loaded_path": path_str, "state": snap})
        except FileNotFoundError:
            # Offline fallback: cycle built-in board scenario so Scan always responds visually
            order = list(session.scenarios.keys())
            current_src = str(session.board_summary.get("timber_id", ""))
            next_id = order[0]
            for i, sid in enumerate(order):
                if session.scenarios[sid]["measurement"].get("timber_id") == current_src:
                    next_id = order[(i + 1) % len(order)]
                    break
            snap = session.load_board_scenario(next_id)
            return JSONResponse({"mode": "simulated", "scenario": next_id, "state": snap})

    @app.post("/api/rescan")
    async def rescan_moved_board(req: RescanBoardRequest | None = None) -> JSONResponse:
        """
        Re-scan an accidentally moved/rotated board, rigidly re-anchor the digital
        drawing (translation + rotation) at 0.00 mm relative drift, and immediately
        re-project onto the board's new table coordinates.
        """
        return JSONResponse(session.rescan_moved_board(req))

    @app.post("/api/rescan/upload")
    async def rescan_moved_board_upload(file: UploadFile = File(...)) -> JSONResponse:
        """Upload a freshly scanned JSON of the bumped board and rigidly re-anchor & re-project."""
        raw = await file.read()
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"JSON inválido: {exc}") from exc
        return JSONResponse(
            session.rescan_moved_board(RescanBoardRequest(measurement=data, auto_project=True))
        )

    @app.post("/api/send")
    async def quick_send() -> JSONResponse:
        """
        One-click Send Drawing action:
        Unblanks projector output and explicitly pushes the active tile payload
        over EWoodXStreamHost (if connected) and WebSocket (/projector).
        """
        with session._lock:
            session.projector_display["blanked"] = False
            payload = session.get_ewoodx_payload()
            stream_sent = False
            if session.stream_bridge.connected:
                stream_sent = session.stream_bridge.publish_projection(payload)
        snap = session._notify_change()
        return JSONResponse({"sent": True, "stream_sent": stream_sent, "state": snap})

    @app.post("/api/step/next")
    async def step_next() -> JSONResponse:
        return JSONResponse(session.step_next())

    @app.post("/api/step/back")
    async def step_back() -> JSONResponse:
        return JSONResponse(session.step_back())

    @app.post("/api/progressive/undo")
    async def progressive_undo() -> JSONResponse:
        return JSONResponse(session.undo_last_region())

    @app.post("/api/progressive/reset")
    async def progressive_reset() -> JSONResponse:
        return JSONResponse(session.reset_regions())

    @app.post("/api/progressive/auto-nest")
    async def progressive_auto_nest() -> JSONResponse:
        return JSONResponse(session.auto_nest_current())

    @app.get("/api/sandbox/opencv-frame")
    async def sandbox_opencv_frame() -> Response:
        if sandbox is None:
            raise HTTPException(status_code=400, detail="El modo Sandbox no está activo.")
        jpeg = sandbox.get_opencv_frame_jpeg(fallback_payload=session.get_ewoodx_payload())
        return Response(
            content=jpeg,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        session.register_ws(ws)
        try:
            await ws.send_text(json.dumps({"type": "state", "data": session.get_state_snapshot()}))
            while True:
                # Keepalive / optional client ping
                raw = await ws.receive_text()
                if raw == "ping":
                    await ws.send_text('{"type":"pong"}')
        except WebSocketDisconnect:
            pass
        finally:
            session.unregister_ws(ws)

    return app
