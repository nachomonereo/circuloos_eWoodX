"""
Magnetic Board-Snap Geometry Engine for WX — eWoodX.

Computes CAD-style magnetic alignment when dragging the full design over the
scanned timber board on the workbench. Works accurately at ANY physical board
orientation (0° straight boards OR angled boards like +5.5° / -3.5°) by
evaluating snap distances in the board's own orthonormal frame (u_b, v_b).

Supported snap targets:
  - Board outer edges & corners (with configurable inner edge margin_mm for
    rough/waney reclaimed timber edges)
  - Board lengthwise & widthwise centerlines
  - Adjacent edges of previously completed/stamped boards (progressive nesting)
  - Angle snap to board orientation (board_angle + k * 90°)
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from framework.design.mosaic_engine import extract_board_oriented_box


@dataclass
class SnapConfig:
    """Configurable magnetic snap parameters for whole-design dragging."""

    enabled: bool = True
    snap_edges: bool = True
    snap_center: bool = True
    snap_prior_boards: bool = True
    snap_angle: bool = True
    threshold_mm: float = 18.0
    margin_mm: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.enabled),
            "snap_edges": bool(self.snap_edges),
            "snap_center": bool(self.snap_center),
            "snap_prior_boards": bool(self.snap_prior_boards),
            "snap_angle": bool(self.snap_angle),
            "threshold_mm": round(float(self.threshold_mm), 1),
            "margin_mm": round(float(self.margin_mm), 1),
        }


def _project_range(pts: list[list[float]], ux: float, uy: float, ox: float, oy: float) -> tuple[float, float, float]:
    vals = [(p[0] - ox) * ux + (p[1] - oy) * uy for p in pts]
    lo, hi = min(vals), max(vals)
    return lo, hi, 0.5 * (lo + hi)


def _line_along_axis(
    ox: float,
    oy: float,
    ux: float,
    uy: float,
    vx: float,
    vy: float,
    fixed_u: float,
    v_lo: float,
    v_hi: float,
    pad: float = 45.0,
) -> list[list[float]]:
    """Build world-mm endpoints for a snap guide line at constant coordinate `fixed_u`."""
    p0x = ox + fixed_u * ux + (v_lo - pad) * vx
    p0y = oy + fixed_u * uy + (v_lo - pad) * vy
    p1x = ox + fixed_u * ux + (v_hi + pad) * vx
    p1y = oy + fixed_u * uy + (v_hi + pad) * vy
    return [[round(p0x, 2), round(p0y, 2)], [round(p1x, 2), round(p1y, 2)]]


def compute_board_snap(
    raw_dx_mm: float,
    raw_dy_mm: float,
    design_corners_world: list[list[float]],
    board_contours_mm: list[list[list[float]]] | None,
    board_bounds: tuple[float, float, float, float],
    snap_cfg: SnapConfig,
    completed_regions_world: list[dict[str, Any]] | None = None,
    overlap_mm: float = 0.0,
) -> dict[str, Any]:
    """
    Evaluate magnetic board-snap for a candidate whole-design translation
    `(raw_dx_mm, raw_dy_mm)`.

    Returns:
        {
            "dx_mm": float,
            "dy_mm": float,
            "snapped": bool,
            "snapped_u": bool,
            "snapped_v": bool,
            "guides": [{"points": [[x0,y0],[x1,y1]], "kind": str, "label": str}, ...],
            "summary": str,
        }
    """
    if not snap_cfg.enabled or not design_corners_world or len(design_corners_world) < 2:
        return {
            "dx_mm": float(raw_dx_mm),
            "dy_mm": float(raw_dy_mm),
            "snapped": False,
            "snapped_u": False,
            "snapped_v": False,
            "guides": [],
            "summary": "",
        }

    thresh = max(1.0, float(snap_cfg.threshold_mm))
    margin = max(0.0, float(snap_cfg.margin_mm))

    bcx, bcy, b_len, b_wid, b_ang = extract_board_oriented_box(board_contours_mm, board_bounds)
    rad = math.radians(b_ang)
    ux, uy = math.cos(rad), math.sin(rad)
    vx, vy = -uy, ux

    # Compute exact board contour projection in its own orthonormal frame
    board_pts = (
        board_contours_mm[0]
        if (board_contours_mm and len(board_contours_mm[0]) >= 3)
        else [
            [board_bounds[0], board_bounds[1]],
            [board_bounds[2], board_bounds[1]],
            [board_bounds[2], board_bounds[3]],
            [board_bounds[0], board_bounds[3]],
        ]
    )
    bu_min, bu_max, bu_mid = _project_range(board_pts, ux, uy, bcx, bcy)
    bv_min, bv_max, bv_mid = _project_range(board_pts, vx, vy, bcx, bcy)

    # Clamp margin safely so it never inverts the board
    safe_m_u = min(margin, max(0.0, (bu_max - bu_min) * 0.45))
    safe_m_v = min(margin, max(0.0, (bv_max - bv_min) * 0.45))

    # Candidate design corners after raw mouse drag
    cand_corners = [[p[0] + raw_dx_mm, p[1] + raw_dy_mm] for p in design_corners_world]
    du_min, du_max, du_mid = _project_range(cand_corners, ux, uy, bcx, bcy)
    dv_min, dv_max, dv_mid = _project_range(cand_corners, vx, vy, bcx, bcy)

    # Collect snap candidates on U (lengthwise) and V (widthwise) axes:
    # tuple = (abs_err, correction_delta, guide_coord, kind, short_tag)
    u_cands: list[tuple[float, float, float, str, str]] = []
    v_cands: list[tuple[float, float, float, str, str]] = []

    if snap_cfg.snap_edges:
        t_u_lo = bu_min + safe_m_u
        t_u_hi = bu_max - safe_m_u
        t_v_lo = bv_min + safe_m_v
        t_v_hi = bv_max - safe_m_v
        m_tag = f" ({int(round(margin))}mm)" if margin > 0.1 else ""
        # Left / Right design edges -> board inset edges
        u_cands.append((abs(t_u_lo - du_min), t_u_lo - du_min, t_u_lo, "edge", f"EDGE L{m_tag}"))
        u_cands.append((abs(t_u_hi - du_max), t_u_hi - du_max, t_u_hi, "edge", f"EDGE R{m_tag}"))
        # Also allow aligning opposite edges when board is smaller than design (progressive nesting!)
        u_cands.append((abs(t_u_hi - du_min), t_u_hi - du_min, t_u_hi, "edge", f"EDGE R{m_tag}"))
        u_cands.append((abs(t_u_lo - du_max), t_u_lo - du_max, t_u_lo, "edge", f"EDGE L{m_tag}"))

        v_cands.append((abs(t_v_lo - dv_min), t_v_lo - dv_min, t_v_lo, "edge", f"EDGE B{m_tag}"))
        v_cands.append((abs(t_v_hi - dv_max), t_v_hi - dv_max, t_v_hi, "edge", f"EDGE T{m_tag}"))
        v_cands.append((abs(t_v_hi - dv_min), t_v_hi - dv_min, t_v_hi, "edge", f"EDGE T{m_tag}"))
        v_cands.append((abs(t_v_lo - dv_max), t_v_lo - dv_max, t_v_lo, "edge", f"EDGE B{m_tag}"))

    if snap_cfg.snap_center:
        u_cands.append((abs(bu_mid - du_mid), bu_mid - du_mid, bu_mid, "center", "CENTER X"))
        v_cands.append((abs(bv_mid - dv_mid), bv_mid - dv_mid, bv_mid, "center", "CENTER Y"))

    if snap_cfg.snap_prior_boards and completed_regions_world:
        for reg in completed_regions_world:
            rpoly = reg.get("polygon_mm") or []
            if len(rpoly) < 3:
                continue
            ridx = reg.get("index", "?")
            # Prior region moves WITH the design during drag! So we compare prior region's
            # moved edges against the stationary physical board's edges!
            moved_rpoly = [[p[0] + raw_dx_mm, p[1] + raw_dy_mm] for p in rpoly]
            ru_min, ru_max, _ = _project_range(moved_rpoly, ux, uy, bcx, bcy)
            rv_min, rv_max, _ = _project_range(moved_rpoly, vx, vy, bcx, bcy)
            # Snap board's left edge flush to prior board's right edge (- overlap)
            u_cands.append((abs((bu_min + overlap_mm) - ru_max), (bu_min + overlap_mm) - ru_max, bu_min, "prior", f"JOIN #{ridx}"))
            u_cands.append((abs((bu_max - overlap_mm) - ru_min), (bu_max - overlap_mm) - ru_min, bu_max, "prior", f"JOIN #{ridx}"))
            v_cands.append((abs((bv_min + overlap_mm) - rv_max), (bv_min + overlap_mm) - rv_max, bv_min, "prior", f"JOIN #{ridx}"))
            v_cands.append((abs((bv_max - overlap_mm) - rv_min), (bv_max - overlap_mm) - rv_min, bv_max, "prior", f"JOIN #{ridx}"))

    best_u = min((c for c in u_cands if c[0] <= thresh), key=lambda c: c[0], default=None)
    best_v = min((c for c in v_cands if c[0] <= thresh), key=lambda c: c[0], default=None)

    corr_u = best_u[1] if best_u is not None else 0.0
    corr_v = best_v[1] if best_v is not None else 0.0

    # Convert board-frame corrections back to world XY
    final_dx = float(raw_dx_mm) + corr_u * ux + corr_v * vx
    final_dy = float(raw_dy_mm) + corr_u * uy + corr_v * vy

    guides: list[dict[str, Any]] = []
    tags: list[str] = []
    span_u_lo = min(bu_min, du_min + corr_u)
    span_u_hi = max(bu_max, du_max + corr_u)
    span_v_lo = min(bv_min, dv_min + corr_v)
    span_v_hi = max(bv_max, dv_max + corr_v)

    if best_u is not None:
        _, _, u_coord, kind, tag = best_u
        guides.append(
            {
                "points": _line_along_axis(bcx, bcy, ux, uy, vx, vy, u_coord, span_v_lo, span_v_hi),
                "kind": kind,
                "label": tag,
            }
        )
        tags.append(tag)

    if best_v is not None:
        _, _, v_coord, kind, tag = best_v
        guides.append(
            {
                "points": _line_along_axis(bcx, bcy, vx, vy, ux, uy, v_coord, span_u_lo, span_u_hi),
                "kind": kind,
                "label": tag,
            }
        )
        tags.append(tag)

    summary = ""
    if tags:
        if len(tags) == 2 and tags[0] == "CENTER X" and tags[1] == "CENTER Y":
            summary = "SNAP · BOARD CENTER"
        else:
            summary = "SNAP · " + " + ".join(tags)

    return {
        "dx_mm": round(final_dx, 2),
        "dy_mm": round(final_dy, 2),
        "snapped": bool(best_u is not None or best_v is not None),
        "snapped_u": best_u is not None,
        "snapped_v": best_v is not None,
        "guides": guides,
        "summary": summary,
    }


def snap_rotation_to_board(
    angle_deg: float,
    board_angle_deg: float,
    snap_cfg: SnapConfig,
    threshold_deg: float = 3.5,
) -> tuple[float, bool]:
    """Snap a design rotation angle to `board_angle + k*90°` when within threshold."""
    if not snap_cfg.enabled or not snap_cfg.snap_angle:
        return float(angle_deg) % 360.0, False
    norm = float(angle_deg) % 360.0
    for k in range(4):
        target = (board_angle_deg + k * 90.0) % 360.0
        diff = ((norm - target + 180.0) % 360.0) - 180.0
        if abs(diff) <= threshold_deg:
            return round(target, 2), True
    return norm, False


def compute_board_margin_polygon(
    board_contours_mm: list[list[list[float]]] | None,
    board_bounds: tuple[float, float, float, float],
    margin_mm: float,
) -> list[list[float]]:
    """Return the inset rectangle polygon inside the oriented board box for visual margin feedback."""
    if margin_mm <= 0.1:
        return []
    bcx, bcy, b_len, b_wid, b_ang = extract_board_oriented_box(board_contours_mm, board_bounds)
    hx = max(5.0, b_len * 0.5 - margin_mm)
    hy = max(5.0, b_wid * 0.5 - margin_mm)
    if hx <= 5.0 or hy <= 5.0:
        return []
    rad = math.radians(b_ang)
    ca, sa = math.cos(rad), math.sin(rad)
    return [
        [round(bcx + lx * ca - ly * sa, 2), round(bcy + lx * sa + ly * ca, 2)]
        for lx, ly in ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy))
    ]
