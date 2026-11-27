"""
Real-Time eWoodX Stream & Measurement Bridge.

Connects the WX Desktop Application directly to Prottay's `EWoodXStreamHost`
(TCP controller channel, default 127.0.0.1:6203):
  - Subscribes to real-time `ewoodx.measurement` frames from sensing.
  - Publishes complete `ewoodx.projector` geometry payloads to Prottay's
    calibrated `EWoodXProjectorComposer` in real time.
  - Sends native remote commands (`set_thickness`, `blank_projection`,
    `restore_projection`, `pause`, `resume`, `save`, `get_status`) to
    `STREAM_PROJECTOR_ID` and `STREAM_CAMERA_ID`.
  - Reads `projector_runtime/timber_*_measurement.json` as real local fallback.

Zero web/HTTP dependencies.
"""

from __future__ import annotations

import copy
import json
import math
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from projects.ewoodx.config.communication import (
    CONTROLLER_STREAM_PORT,
    STREAM_CAMERA_ID,
    STREAM_HOST,
    STREAM_PROJECTOR_ID,
)
from projects.ewoodx.config.projection import (
    PROJECTOR_RUNTIME_ROOT,
)
from projects.ewoodx.config.sensing import (
    TABLE_HEIGHT_MM,
    TABLE_WIDTH_MM,
)
from projects.ewoodx.operations.projection.projector_geometry import (
    ProjectorGeometry,
)
from projects.ewoodx.operations.streaming.stream_common import (
    MEASUREMENT,
    PROJECTOR,
    STATUS,
    StreamEndpointBase,
)
from projects.ewoodx.config.design import DEFAULT_PROJECTION_COLORS, STREAM_DESIGN_AGENT_ID


def _make_rect_board_from_dims(
    length_mm: float,
    width_mm: float,
    thickness_mm: float = 20.0,
    angle_deg: float = 0.0,
    timber_id: str = "JSON-BOARD",
) -> dict[str, Any]:
    """Pure geometry helper for simplified dimension-only JSON files (no simulation dependency)."""
    cx = float(TABLE_WIDTH_MM) * 0.5
    cy = float(TABLE_HEIGHT_MM) * 0.5
    hx, hy = max(50.0, length_mm) * 0.5, max(50.0, width_mm) * 0.5
    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    corners = [
        [round(cx + lx * ca - ly * sa, 2), round(cy + lx * sa + ly * ca, 2)]
        for lx, ly in ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy))
    ]
    return {
        "timber_id": timber_id,
        "length_mm": round(max(length_mm, width_mm), 2),
        "width_mm": round(min(length_mm, width_mm), 2),
        "thickness_mm": round(max(0.0, thickness_mm), 1),
        "timber_thickness_mm": round(max(0.0, thickness_mm), 1),
        "corners_mm": corners,
        "contour_mm": corners,
        "holes_mm": [],
        "defects": [],
    }


def normalize_input_board_json(raw_data: dict[str, Any], source_name: str = "measurement.json") -> dict[str, Any]:
    """Normalize native eWoodX single/multi-timber JSON or simplified dimension JSON."""
    if not isinstance(raw_data, dict):
        raise ValueError("Board JSON must contain a root object ({...}).")

    has_geometry = bool(
        raw_data.get("contour_mm")
        or raw_data.get("corners_mm")
        or raw_data.get("timbers")
        or raw_data.get("timber_contour")
    )

    if not has_geometry:
        length_mm = (
            raw_data.get("length_mm")
            or raw_data.get("width_mm")
            or raw_data.get("board_width_mm")
            or raw_data.get("table_width_mm")
        )
        width_mm = (
            raw_data.get("height_mm")
            or raw_data.get("board_height_mm")
            or (raw_data.get("width_mm") if raw_data.get("length_mm") is not None else None)
            or raw_data.get("table_height_mm")
        )
        if length_mm is None and raw_data.get("length_m") is not None:
            length_mm = float(raw_data["length_m"]) * 1000.0
        if length_mm is None and raw_data.get("width_m") is not None:
            length_mm = float(raw_data["width_m"]) * 1000.0
        if width_mm is None and raw_data.get("height_m") is not None:
            width_mm = float(raw_data["height_m"]) * 1000.0
        if width_mm is None and raw_data.get("width_m") is not None and raw_data.get("length_m") is not None:
            width_mm = float(raw_data["width_m"]) * 1000.0

        if length_mm is None or width_mm is None:
            raise ValueError(
                "JSON contains neither contour_mm/timbers nor recognizable dimensions "
                "(length_mm + width_mm, width_mm + height_mm, or width_m + height_m)."
            )

        thickness_mm = float(raw_data.get("thickness_mm", raw_data.get("timber_thickness_mm", 20.0)) or 20.0)
        angle_deg = float(raw_data.get("angle_deg", 0.0) or 0.0)
        raw_data = _make_rect_board_from_dims(
            length_mm=float(length_mm),
            width_mm=float(width_mm),
            thickness_mm=thickness_mm,
            angle_deg=angle_deg,
            timber_id=str(raw_data.get("timber_id", "JSON-BOARD")),
        )

    prepared = ProjectorGeometry.prepare_measurement(raw_data)
    prepared["source"] = source_name
    return prepared


def extract_board_summary(measurement: dict[str, Any] | None) -> dict[str, Any] | None:
    """Extract normalized board contours, bounding box, center, and primary angle."""
    if not measurement:
        return None

    raw_contours = measurement.get("contour_mm") or []
    contours: list[list[list[float]]] = []
    if raw_contours:
        first = raw_contours[0]
        if isinstance(first, (list, tuple)) and len(first) == 2 and isinstance(first[0], (int, float)):
            contours = [[[float(p[0]), float(p[1])] for p in raw_contours]]
        else:
            for c in raw_contours:
                if isinstance(c, (list, tuple)) and len(c) >= 3:
                    contours.append([[float(p[0]), float(p[1])] for p in c])

    raw_corners = measurement.get("corners_mm") or []
    corner_groups: list[list[list[float]]] = []
    if raw_corners:
        first = raw_corners[0]
        if isinstance(first, (list, tuple)) and len(first) == 2 and isinstance(first[0], (int, float)):
            corner_groups = [[[float(p[0]), float(p[1])] for p in raw_corners]]
        else:
            for cg in raw_corners:
                if isinstance(cg, (list, tuple)) and len(cg) >= 3:
                    corner_groups.append([[float(p[0]), float(p[1])] for p in cg])

    all_pts = [pt for poly in contours for pt in poly]
    if not all_pts:
        all_pts = [pt for cg in corner_groups for pt in cg]

    if not all_pts:
        return None

    min_x = min(p[0] for p in all_pts)
    max_x = max(p[0] for p in all_pts)
    min_y = min(p[1] for p in all_pts)
    max_y = max(p[1] for p in all_pts)

    angle_deg = 0.0
    if corner_groups and len(corner_groups[0]) >= 2:
        cg = corner_groups[0]
        best_len = -1.0
        for i in range(len(cg)):
            p0 = cg[i]
            p1 = cg[(i + 1) % len(cg)]
            dx, dy = p1[0] - p0[0], p1[1] - p0[1]
            dist = math.hypot(dx, dy)
            if dist > best_len:
                best_len = dist
                ang = math.degrees(math.atan2(dy, dx))
                while ang > 90.0:
                    ang -= 180.0
                while ang < -90.0:
                    ang += 180.0
                angle_deg = ang

    return {
        "source": measurement.get("source", "unknown"),
        "timber_id": measurement.get("timber_id", measurement.get("capture_id", "N/A")),
        "length_mm": round(float(measurement.get("length_mm", max_x - min_x) or (max_x - min_x)), 2),
        "width_mm": round(float(measurement.get("width_mm", max_y - min_y) or (max_y - min_y)), 2),
        "thickness_mm": round(
            float(measurement.get("thickness_mm", measurement.get("timber_thickness_mm", 0.0)) or 0.0),
            2,
        ),
        "thickness_source": measurement.get("thickness_source", "manual"),
        "timber_count": len(contours),
        "bounds": {
            "min_x": round(min_x, 2),
            "min_y": round(min_y, 2),
            "max_x": round(max_x, 2),
            "max_y": round(max_y, 2),
            "width_mm": round(max_x - min_x, 2),
            "height_mm": round(max_y - min_y, 2),
            "center_x": round(0.5 * (min_x + max_x), 2),
            "center_y": round(0.5 * (min_y + max_y), 2),
        },
        "angle_deg": round(angle_deg, 2),
        "contours_mm": contours,
        "corners_mm": corner_groups,
        "holes_mm": measurement.get("holes_mm") or [],
        "defects": measurement.get("defects") or [],
    }


def load_latest_runtime_measurement(runtime_root: Path | None = None) -> tuple[dict[str, Any] | None, str | None]:
    """Load the latest real `timber_*_measurement.json` from Prottay's projector_runtime."""
    root = Path(runtime_root or PROJECTOR_RUNTIME_ROOT)
    if not root.exists():
        return None, None
    files = list(root.glob("timber_*_measurement.json"))
    if not files:
        return None, None
    latest = max(files, key=lambda p: p.stat().st_mtime_ns)
    with latest.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    return normalize_input_board_json(raw, source_name=f"runtime:{latest.name}"), str(latest)


def build_ewoodx_projector_payload(
    measurement: dict[str, Any] | None,
    mosaic_result: dict[str, Any],
    show_board_contour: bool = True,
    colors: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build a complete geometry dictionary directly compatible with Prottay's ProjectorRenderer."""
    palette = {**DEFAULT_PROJECTION_COLORS, **(colors or {})}
    proj = mosaic_result["projection_geometry"]
    meas = measurement or {}

    cut_combined = list(proj.get("cut_geo", []))
    joint_cut_polys = [jc["points"] for jc in proj.get("joint_cut_lines", []) if jc.get("points")]
    for jc_poly in joint_cut_polys:
        cut_combined.append(jc_poly)

    mill_combined = list(proj.get("mill_geo", []))
    for border_poly in proj.get("tile_border", []):
        mill_combined.append(border_poly)
    for seam_poly in proj.get("seam_lines", []):
        if seam_poly not in joint_cut_polys:
            mill_combined.append(seam_poly)

    return {
        "source": "wx_native_app",
        "timber_id": meas.get("timber_id", "N/A"),
        "length_mm": float(meas.get("length_mm", 0.0) or 0.0),
        "width_mm": float(meas.get("width_mm", 0.0) or 0.0),
        "thickness_mm": float(meas.get("thickness_mm", meas.get("timber_thickness_mm", 0.0)) or 0.0),
        "contour_mm": copy.deepcopy(meas.get("contour_mm", [])) if (show_board_contour and meas) else [],
        "holes_mm": copy.deepcopy(meas.get("holes_mm", [])) if (show_board_contour and meas) else [],
        "corners_mm": copy.deepcopy(meas.get("corners_mm", [])) if (show_board_contour and meas) else [],
        "defects": copy.deepcopy(meas.get("defects", [])) if (show_board_contour and meas) else [],
        "cut_geo": cut_combined,
        "joint_cut_geo": joint_cut_polys,
        "mill_geo": mill_combined,
        "points_geo": proj.get("points_geo", []),
        "labels": [
            {
                **lb,
                "text": str(lb.get("text", "")).replace("·", "-").replace("×", "x").replace("°", "deg"),
            }
            if isinstance(lb, dict)
            else lb
            for lb in proj.get("labels", [])
        ],
        "timber_color": palette["timber_color"],
        "cut_color": palette["cut_color"],
        "mill_color": palette["mill_color"],
        "point_color": palette["point_color"],
        "label_color": palette["label_color"],
        "cut_thickness_px": 3,
        "mill_thickness_px": 2,
        "drill_radius_px": 7,
        "mosaic_meta": {
            "active_tile": mosaic_result.get("active_tile"),
            "tile_count": len(mosaic_result.get("tiles", [])),
            "projection_window": mosaic_result.get("projection_window"),
        },
    }


class DesignStreamService:
    """
    Non-blocking real-time bridge to Prottay's EWoodXStreamHost.

    - Subscribes to `ewoodx.measurement` & `ewoodx.status`.
    - Publishes `ewoodx.projector` payloads in real time.
    - Sends remote commands to `STREAM_PROJECTOR_ID` and `STREAM_CAMERA_ID`.
    """

    def __init__(
        self,
        agent_id: str = STREAM_DESIGN_AGENT_ID,
        host: str = STREAM_HOST,
        port: int = CONTROLLER_STREAM_PORT,
        on_measurement: Callable[[dict[str, Any]], None] | None = None,
        on_status: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.agent_id = agent_id
        self.host = host
        self.port = int(port)
        self._on_measurement = on_measurement
        self._on_status = on_status
        self._lock = threading.Lock()
        self._endpoint: StreamEndpointBase | None = None
        self.last_error: str | None = None
        self.published_frames: int = 0
        self.received_measurements: int = 0
        self.last_publish_time: float = 0.0
        self.last_measurement_time: float = 0.0
        self.measured_fps: float = 0.0
        self._fps_window: list[float] = []

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._endpoint is not None and self._endpoint.connected

    def connect(self, host: str | None = None, port: int | None = None) -> dict[str, Any]:
        with self._lock:
            if host:
                self.host = host
            if port is not None:
                self.port = int(port)

            if self._endpoint is not None:
                try:
                    self._endpoint.stop()
                except Exception:
                    pass
                self._endpoint = None

            endpoint = StreamEndpointBase(
                agent_id=self.agent_id,
                roles=["design", "controller"],
                host=self.host,
                port=self.port,
                stream_topics=[PROJECTOR],
                on_stream=self._handle_stream_message,
            )
            try:
                endpoint.start(subscribe=[MEASUREMENT, STATUS])
                self._endpoint = endpoint
                self.last_error = None
            except Exception as exc:
                self.last_error = str(exc)
                self._endpoint = None
                return self.status()

        return self.status()

    def disconnect(self) -> dict[str, Any]:
        with self._lock:
            if self._endpoint is not None:
                try:
                    if self._endpoint.connected:
                        self._endpoint.publish_latest(PROJECTOR, {"gh_connected": False})
                        time.sleep(0.05)
                except Exception:
                    pass
                try:
                    self._endpoint.stop()
                except Exception:
                    pass
                self._endpoint = None
        return self.status()

    def publish_projection(self, payload: dict[str, Any]) -> bool:
        with self._lock:
            if self._endpoint is None or not self._endpoint.connected:
                return False
            try:
                self._endpoint.publish_latest(PROJECTOR, payload)
                self.published_frames += 1
                self.last_publish_time = time.time()
                self.last_error = None
                return True
            except Exception as exc:
                self.last_error = str(exc)
                return False

    def publish_blank(self) -> bool:
        """Send an empty black geometry frame (keeps control without reverting to raw sensing)."""
        return self.publish_projection(
            {
                "source": "wx_native_app_blank",
                "contour_mm": [],
                "corners_mm": [],
                "holes_mm": [],
                "defects": [],
                "cut_geo": [],
                "mill_geo": [],
                "points_geo": [],
                "labels": [],
                "thickness_mm": 0.0,
            }
        )

    def send_remote_command(
        self,
        target: str,
        command: str,
        parameters: dict[str, Any] | None = None,
    ) -> str | None:
        """Send a Prottay controller command to camera or projector agent."""
        with self._lock:
            if self._endpoint is None or not self._endpoint.connected:
                return None
            try:
                return self._endpoint.send_command(
                    target=target,
                    command=command,
                    parameters=parameters or {},
                )
            except Exception as exc:
                self.last_error = str(exc)
                return None

    def set_remote_projector_thickness(self, thickness_mm: float) -> str | None:
        return self.send_remote_command(
            target=STREAM_PROJECTOR_ID,
            command="set_thickness",
            parameters={"thickness_mm": float(thickness_mm)},
        )

    def request_projector_blank(self) -> str | None:
        session_id = f"wx-rescan-{uuid.uuid4().hex[:8]}"
        req = self.send_remote_command(
            target=STREAM_PROJECTOR_ID,
            command="blank_projection",
            parameters={"session_id": session_id},
        )
        return session_id if req else None

    def request_projector_restore(self, session_id: str) -> str | None:
        return self.send_remote_command(
            target=STREAM_PROJECTOR_ID,
            command="restore_projection",
            parameters={"session_id": session_id},
        )

    def request_camera_save(self) -> str | None:
        return self.send_remote_command(target=STREAM_CAMERA_ID, command="save")

    def _handle_stream_message(self, message: dict[str, Any]) -> None:
        msg_type = message.get("type")
        payload = message.get("payload")
        if msg_type == STATUS:
            if isinstance(payload, dict) and self._on_status is not None:
                try:
                    self._on_status(payload)
                except Exception:
                    pass
            return

        if msg_type != MEASUREMENT or not isinstance(payload, dict):
            return

        now = time.monotonic()
        self.received_measurements += 1
        self.last_measurement_time = time.time()
        self._fps_window.append(now)
        self._fps_window = [t for t in self._fps_window if now - t <= 2.0]
        if len(self._fps_window) >= 2:
            span = self._fps_window[-1] - self._fps_window[0]
            self.measured_fps = round((len(self._fps_window) - 1) / max(span, 0.05), 1)
        else:
            self.measured_fps = 0.0

        if self._on_measurement is not None:
            try:
                prepared = normalize_input_board_json(payload, source_name="ewoodx.measurement (live)")
                self._on_measurement(prepared)
            except Exception as exc:
                self.last_error = f"Measurement stream error: {exc}"

    def status(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "host": self.host,
            "port": self.port,
            "agent_id": self.agent_id,
            "published_frames": self.published_frames,
            "received_measurements": self.received_measurements,
            "measured_fps": self.measured_fps,
            "last_measurement_time": self.last_measurement_time,
            "last_error": self.last_error,
        }


EWoodXRealtimeBridge = DesignStreamService
