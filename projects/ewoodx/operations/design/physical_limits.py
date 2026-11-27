"""
eWoodX Physical Hardware Limitations & Optical Envelope Analyzer.

Explicitly models the physical geometry and sensor/projector constraints of
Prottay's circuloos_eWoodX hardware rig:
  1. Calibrated Table Bounds (1780 x 1040 mm) & 4 ArUco Corner Keep-Out Zones
     (150 mm Angetube / 100 mm Arducam + dilation clearance) — all 4 markers
     must remain unobstructed for live homography.
  2. Asymmetric Ceiling Projector 3D Parallax:
     Mounted at (PROJECTOR_POS_X_MM=920, PROJECTOR_POS_Y_MM=50, Z=2300 mm).
     Board thickness shifts projected rays outward from (920, 50) by
     scale = H / (H - t), up to ~17.5 mm on a 40 mm board at Y=1040 mm.
  3. Calibrated Projector FOV Envelope (via H_world_to_projector^-1) at both
     table plane (z=0) and timber top surface (z=thickness_mm), plus pixel
     clipping detection for projected cut/mill lines.
  4. Optical Resolution (mm/px) & physical beam line width (mm).
  5. Camera Segmentation Constraints (SingleTimberSegmenter aspect_ratio >= 1.8
     vs MultiTimberSegmenter) & Projector-Camera Light Interference
     (CaptureSync blanking check).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from projects.ewoodx.config import (
    ANGETUBE_CAMERA_HEIGHT_MM,
    ANGETUBE_MARKER_SIZE_MM,
    ARDUCAM_CAMERA_HEIGHT_MM,
    ARDUCAM_MARKER_SIZE_MM,
    CALIBRATION_ROOT,
    ENABLE_SYNCHRONIZATION,
    PROJECTOR_CALIBRATION_MODE,
    PROJECTOR_HEIGHT,
    PROJECTOR_HEIGHT_MM,
    PROJECTOR_OFFSET_X_MM,
    PROJECTOR_OFFSET_Y_MM,
    PROJECTOR_POS_X_MM,
    PROJECTOR_POS_Y_MM,
    PROJECTOR_WIDTH,
    TABLE_HEIGHT_MM,
    TABLE_WIDTH_MM,
)
from projects.ewoodx.config.design import (
    ARUCO_KEEP_OUT_CLEARANCE_MM,
    MAX_RECOMMENDED_THICKNESS_MM,
    SINGLE_SEGMENTER_MIN_ASPECT_RATIO,
)
from projects.ewoodx.operations.projection.projector_geometry import (
    ProjectorGeometry,
)


def _reference_preview_homography(
    table_w_mm: float,
    table_h_mm: float,
    proj_w_px: int,
    proj_h_px: int,
    margin_ratio: float = 0.04,
) -> np.ndarray:
    """
    Build a clean aspect-preserving world-mm -> projector-px homography when
    no physical projector calibration NPZ exists yet on this workstation.
    Matches Prottay's world coordinate convention:
      Marker 1 (0, 0)         -> Bottom-Left  of projector image
      Marker 0 (W, 0)         -> Bottom-Right of projector image
      Marker 2 (0, H)         -> Top-Left     of projector image
      Marker 3 (W, H)         -> Top-Right    of projector image
    """
    mx = proj_w_px * margin_ratio
    my = proj_h_px * margin_ratio
    avail_w = max(10.0, proj_w_px - 2.0 * mx)
    avail_h = max(10.0, proj_h_px - 2.0 * my)
    scale = min(avail_w / max(1.0, table_w_mm), avail_h / max(1.0, table_h_mm))
    draw_w = table_w_mm * scale
    draw_h = table_h_mm * scale
    ox = (proj_w_px - draw_w) * 0.5
    oy = (proj_h_px - draw_h) * 0.5

    world_pts = np.array(
        [
            [0.0, 0.0],
            [table_w_mm, 0.0],
            [0.0, table_h_mm],
            [table_w_mm, table_h_mm],
        ],
        dtype=np.float32,
    )
    # World +Y points toward Marker 2 (top of table), projector +Y points down
    proj_pts = np.array(
        [
            [ox, oy + draw_h],
            [ox + draw_w, oy + draw_h],
            [ox, oy],
            [ox + draw_w, oy],
        ],
        dtype=np.float32,
    )
    H, _ = cv2.findHomography(world_pts, proj_pts, method=0)
    return np.asarray(H, dtype=np.float32)


def load_active_projector_geometry(
    table_w_mm: float | None = None,
    table_h_mm: float | None = None,
) -> tuple[ProjectorGeometry, bool, Path]:
    """
    Load Prottay's calibrated ProjectorGeometry from `calibration_data/projector/<mode>/`.
    Returns `(geometry, is_calibrated, homography_path)`.
    """
    tw = float(table_w_mm if table_w_mm is not None else TABLE_WIDTH_MM)
    th = float(table_h_mm if table_h_mm is not None else TABLE_HEIGHT_MM)
    calib_file = (
        Path(CALIBRATION_ROOT)
        / "projector"
        / str(PROJECTOR_CALIBRATION_MODE)
        / "projector_homography.npz"
    )

    if calib_file.is_file():
        try:
            H = ProjectorGeometry.load_homography(calib_file)
            geom = ProjectorGeometry(
                homography=H,
                projector_height_mm=float(PROJECTOR_HEIGHT_MM),
                projector_pos_x_mm=float(PROJECTOR_POS_X_MM),
                projector_pos_y_mm=float(PROJECTOR_POS_Y_MM),
            )
            return geom, True, calib_file
        except Exception:
            pass

    H_ref = _reference_preview_homography(tw, th, int(PROJECTOR_WIDTH), int(PROJECTOR_HEIGHT))
    geom = ProjectorGeometry(
        homography=H_ref,
        projector_height_mm=float(PROJECTOR_HEIGHT_MM),
        projector_pos_x_mm=float(PROJECTOR_POS_X_MM),
        projector_pos_y_mm=float(PROJECTOR_POS_Y_MM),
    )
    return geom, False, calib_file


def compute_aruco_keepout_zones(
    table_w_mm: float,
    table_h_mm: float,
    equipment: str = "webcam",
    clearance_mm: float = ARUCO_KEEP_OUT_CLEARANCE_MM,
) -> list[dict[str, Any]]:
    """
    Return the 4 physical ArUco corner keep-out squares in world table mm.
    Marker layout matches Prottay's `config/sensing.py`:
      Marker 1: (0, 0)         Marker 0: (W, 0)
      Marker 2: (0, H)         Marker 3: (W, H)
    """
    base_size = (
        float(ANGETUBE_MARKER_SIZE_MM)
        if equipment.lower() == "webcam"
        else float(ARDUCAM_MARKER_SIZE_MM)
    )
    size = base_size + float(clearance_mm)
    return [
        {
            "marker_id": 1,
            "corner": "bottom_left",
            "x0": 0.0,
            "y0": 0.0,
            "x1": round(size, 1),
            "y1": round(size, 1),
            "marker_size_mm": base_size,
        },
        {
            "marker_id": 0,
            "corner": "bottom_right",
            "x0": round(table_w_mm - size, 1),
            "y0": 0.0,
            "x1": round(table_w_mm, 1),
            "y1": round(size, 1),
            "marker_size_mm": base_size,
        },
        {
            "marker_id": 2,
            "corner": "top_left",
            "x0": 0.0,
            "y0": round(table_h_mm - size, 1),
            "x1": round(size, 1),
            "y1": round(table_h_mm, 1),
            "marker_size_mm": base_size,
        },
        {
            "marker_id": 3,
            "corner": "top_right",
            "x0": round(table_w_mm - size, 1),
            "y0": round(table_h_mm - size, 1),
            "x1": round(table_w_mm, 1),
            "y1": round(table_h_mm, 1),
            "marker_size_mm": base_size,
        },
    ]


def _poly_intersects_rect(poly: list[list[float]], x0: float, y0: float, x1: float, y1: float) -> bool:
    """Fast exact check whether a closed 2D polygon overlaps an axis-aligned rectangle."""
    if not poly or len(poly) < 3:
        return False
    pxs = [p[0] for p in poly]
    pys = [p[1] for p in poly]
    if max(pxs) < x0 or min(pxs) > x1 or max(pys) < y0 or min(pys) > y1:
        return False

    # Any polygon vertex inside rect
    for x, y in poly:
        if x0 <= x <= x1 and y0 <= y <= y1:
            return True

    # Any rect corner inside polygon
    contour = np.asarray(poly, dtype=np.float32).reshape(-1, 1, 2)
    for rx, ry in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        if cv2.pointPolygonTest(contour, (float(rx), float(ry)), False) >= 0:
            return True

    # Segment-rect intersection using Liang-Barsky on each edge
    n = len(poly)
    for i in range(n):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n]
        dx = bx - ax
        dy = by - ay
        t0, t1 = 0.0, 1.0
        hit = True
        for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
            if abs(p) < 1e-9:
                if q < 0:
                    hit = False
                    break
            else:
                r = q / p
                if p < 0:
                    if r > t1:
                        hit = False
                        break
                    t0 = max(t0, r)
                else:
                    if r < t0:
                        hit = False
                        break
                    t1 = min(t1, r)
        if hit and t0 <= t1:
            return True
    return False


def compute_projector_fov_polygon(
    geometry: ProjectorGeometry,
    proj_w_px: int,
    proj_h_px: int,
    thickness_mm: float = 0.0,
    off_x_mm: float = 0.0,
    off_y_mm: float = 0.0,
) -> list[list[float]]:
    """
    Map the 4 pixel corners of the ceiling projector back into world table mm
    at timber top height `thickness_mm` (exact inverse of ProjectorGeometry.world_to_projector).
    """
    try:
        H_inv = np.linalg.inv(np.asarray(geometry.homography, dtype=np.float64))
    except np.linalg.LinAlgError:
        return []

    px_corners = np.array(
        [
            [0.0, 0.0],
            [float(proj_w_px), 0.0],
            [float(proj_w_px), float(proj_h_px)],
            [0.0, float(proj_h_px)],
        ],
        dtype=np.float64,
    ).reshape(-1, 1, 2)

    world_plane = cv2.perspectiveTransform(px_corners, H_inv).reshape(-1, 2)

    # Invert parallax expansion:
    # P_proj_plane = C + (P_world + off - C) * (H / (H - t))
    # => P_world = C + (P_proj_plane - C) * ((H - t) / H) - off
    inv_scale = 1.0
    if thickness_mm > 0.0 and geometry.projector_height_mm > thickness_mm:
        inv_scale = (geometry.projector_height_mm - thickness_mm) / geometry.projector_height_mm

    cx = geometry.projector_pos_x_mm
    cy = geometry.projector_pos_y_mm
    out: list[list[float]] = []
    for wx, wy in world_plane:
        tx = cx + (float(wx) - cx) * inv_scale - off_x_mm
        ty = cy + (float(wy) - cy) * inv_scale - off_y_mm
        out.append([round(tx, 1), round(ty, 1)])
    return out


def analyze_physical_limits(
    board_summary: dict[str, Any] | None,
    projection_geometry: dict[str, Any] | None,
    table_w_mm: float | None = None,
    table_h_mm: float | None = None,
    equipment: str = "webcam",
    segmentation_mode: str = "multi",
    projector_active: bool = False,
    sync_enabled: bool | None = None,
    input_mode: str = "simulation",
    fine_offset_x_mm: float | None = None,
    fine_offset_y_mm: float | None = None,
) -> dict[str, Any]:
    """
    Evaluate all physical hardware constraints of the current eWoodX state and
    return structured warnings, ArUco zones, projector FOV polygon, optical
    resolution, and 3D parallax vectors.
    """
    tw = float(table_w_mm if table_w_mm is not None else TABLE_WIDTH_MM)
    th = float(table_h_mm if table_h_mm is not None else TABLE_HEIGHT_MM)
    pw = int(PROJECTOR_WIDTH)
    ph = int(PROJECTOR_HEIGHT)
    off_x = float(PROJECTOR_OFFSET_X_MM if fine_offset_x_mm is None else fine_offset_x_mm)
    off_y = float(PROJECTOR_OFFSET_Y_MM if fine_offset_y_mm is None else fine_offset_y_mm)
    use_sync = bool(ENABLE_SYNCHRONIZATION if sync_enabled is None else sync_enabled)

    geom, is_calibrated, calib_file = load_active_projector_geometry(tw, th)
    aruco_zones = compute_aruco_keepout_zones(tw, th, equipment=equipment)

    thickness_mm = 0.0
    contours: list[list[list[float]]] = []
    if board_summary:
        thickness_mm = float(board_summary.get("thickness_mm", 0.0) or 0.0)
        contours = board_summary.get("contours_mm") or []

    fov_table_poly = compute_projector_fov_polygon(geom, pw, ph, thickness_mm=0.0, off_x_mm=off_x, off_y_mm=off_y)
    fov_surface_poly = compute_projector_fov_polygon(
        geom, pw, ph, thickness_mm=thickness_mm, off_x_mm=off_x, off_y_mm=off_y
    )

    # Effective mm/px resolution at table center
    p0 = geom.world_to_projector([[tw * 0.5, th * 0.5]], off_x=off_x, off_y=off_y, thickness_mm=0.0)[0]
    px_step = geom.world_to_projector([[tw * 0.5 + 100.0, th * 0.5]], off_x=off_x, off_y=off_y, thickness_mm=0.0)[0]
    py_step = geom.world_to_projector([[tw * 0.5, th * 0.5 + 100.0]], off_x=off_x, off_y=off_y, thickness_mm=0.0)[0]
    px_per_100x = max(1e-3, float(np.hypot(px_step[0] - p0[0], px_step[1] - p0[1])))
    px_per_100y = max(1e-3, float(np.hypot(py_step[0] - p0[0], py_step[1] - p0[1])))
    mm_per_px_x = round(100.0 / px_per_100x, 2)
    mm_per_px_y = round(100.0 / px_per_100y, 2)
    beam_width_mm = round(3.0 * 0.5 * (mm_per_px_x + mm_per_px_y), 2)

    warnings: list[dict[str, Any]] = []

    # 1. ArUco Keep-Out Collision Check
    occluded_markers: list[int] = []
    for zone in aruco_zones:
        hit = any(_poly_intersects_rect(c, zone["x0"], zone["y0"], zone["x1"], zone["y1"]) for c in contours)
        zone["occluded"] = hit
        if hit:
            occluded_markers.append(int(zone["marker_id"]))

    if occluded_markers:
        warnings.append(
            {
                "code": "aruco_occluded",
                "severity": "critical",
                "markers": occluded_markers,
                "params": {"markers": ", ".join(f"M{m}" for m in occluded_markers)},
            }
        )

    # 2. Physical Table Envelope Check
    out_of_table = False
    for c in contours:
        for x, y in c:
            if x < -1.0 or x > tw + 1.0 or y < -1.0 or y > th + 1.0:
                out_of_table = True
                break
        if out_of_table:
            break
    if out_of_table:
        warnings.append({"code": "out_of_table", "severity": "critical", "params": {}})

    # 3. 3D Parallax Vectors & Shift Magnitude
    parallax_vectors: list[dict[str, Any]] = []
    max_parallax_shift_mm = 0.0
    if thickness_mm > 0.0 and geom.projector_height_mm > thickness_mm:
        scale_factor = geom.projector_height_mm / (geom.projector_height_mm - thickness_mm)
        sample_pts = [pt for c in contours for pt in c]
        for x, y in sample_pts[:16]:
            sx = geom.projector_pos_x_mm + (x - geom.projector_pos_x_mm) * scale_factor
            sy = geom.projector_pos_y_mm + (y - geom.projector_pos_y_mm) * scale_factor
            shift = math.hypot(sx - x, sy - y)
            max_parallax_shift_mm = max(max_parallax_shift_mm, shift)
            parallax_vectors.append(
                {
                    "from": [round(x, 1), round(y, 1)],
                    "to": [round(sx, 1), round(sy, 1)],
                    "shift_mm": round(shift, 2),
                }
            )

    if max_parallax_shift_mm >= 10.0 or thickness_mm > MAX_RECOMMENDED_THICKNESS_MM:
        warnings.append(
            {
                "code": "high_parallax",
                "severity": "warn",
                "params": {
                    "thick": thickness_mm,
                    "shift": max_parallax_shift_mm,
                    "px": geom.projector_pos_x_mm,
                    "py": geom.projector_pos_y_mm,
                    "pz": geom.projector_height_mm,
                },
            }
        )

    # 4. Calibrated Projector FOV Clipping Check on Projected Geometry
    out_of_fov_count = 0
    if projection_geometry:
        test_pts: list[list[float]] = []
        for key in ("cut_geo", "mill_geo"):
            for poly in projection_geometry.get(key) or []:
                for pt in poly:
                    test_pts.append([float(pt[0]), float(pt[1])])
        for jc in projection_geometry.get("joint_cut_lines") or []:
            for pt in jc.get("points") or []:
                test_pts.append([float(pt[0]), float(pt[1])])
        for pt in projection_geometry.get("points_geo") or []:
            test_pts.append([float(pt[0]), float(pt[1])])

        if test_pts:
            proj_px = geom.world_to_projector(
                test_pts,
                off_x=off_x,
                off_y=off_y,
                thickness_mm=thickness_mm,
            )
            for px, py in proj_px:
                if px < 0.0 or px > pw or py < 0.0 or py > ph:
                    out_of_fov_count += 1

    if out_of_fov_count > 0:
        warnings.append(
            {
                "code": "out_of_fov",
                "severity": "critical",
                "params": {"count": out_of_fov_count, "thick": thickness_mm},
            }
        )

    # 5. Single-Timber Segmenter Aspect Ratio Constraint (< 1.8 fails in Prottay's SingleTimberSegmenter!)
    if board_summary and segmentation_mode == "single":
        blen = float(board_summary.get("length_mm", 0.0) or 0.0)
        bwid = float(board_summary.get("width_mm", 0.0) or 0.0)
        if blen > 0.0 and bwid > 0.0:
            ar = max(blen, bwid) / max(1.0, min(blen, bwid))
            if ar < SINGLE_SEGMENTER_MIN_ASPECT_RATIO:
                warnings.append(
                    {
                        "code": "single_aspect_risk",
                        "severity": "warn",
                        "params": {"ar": ar},
                    }
                )

    # 6. Calibration & Synchronization Status
    if not is_calibrated:
        warnings.append({"code": "projector_uncalibrated", "severity": "info", "params": {}})

    if input_mode == "live" and projector_active and not use_sync:
        warnings.append({"code": "sync_disabled_interference", "severity": "warn", "params": {}})

    cam_height = (
        float(ANGETUBE_CAMERA_HEIGHT_MM)
        if equipment.lower() == "webcam"
        else float(ARDUCAM_CAMERA_HEIGHT_MM)
    )
    cam_parallax_scale = (
        round((cam_height - thickness_mm) / cam_height, 5)
        if thickness_mm > 0.0 and cam_height > thickness_mm
        else 1.0
    )

    return {
        "table_width_mm": tw,
        "table_height_mm": th,
        "equipment": equipment,
        "segmentation_mode": segmentation_mode,
        "camera_height_mm": cam_height,
        "camera_parallax_scale": cam_parallax_scale,
        "projector_pos_mm": [
            float(geom.projector_pos_x_mm),
            float(geom.projector_pos_y_mm),
            float(geom.projector_height_mm),
        ],
        "projector_resolution_px": [pw, ph],
        "projector_calibrated": is_calibrated,
        "projector_calibration_file": str(calib_file),
        "mm_per_px": [mm_per_px_x, mm_per_px_y],
        "cut_beam_width_mm": beam_width_mm,
        "thickness_mm": thickness_mm,
        "max_parallax_shift_mm": round(max_parallax_shift_mm, 2),
        "parallax_vectors": parallax_vectors,
        "aruco_zones": aruco_zones,
        "aruco_occluded_ids": occluded_markers,
        "out_of_table": out_of_table,
        "out_of_fov_count": out_of_fov_count,
        "fov_table_polygon_mm": fov_table_poly,
        "fov_surface_polygon_mm": fov_surface_poly,
        "sync_enabled": use_sync,
        "warnings": warnings,
        "ok": not any(w["severity"] == "critical" for w in warnings),
    }
