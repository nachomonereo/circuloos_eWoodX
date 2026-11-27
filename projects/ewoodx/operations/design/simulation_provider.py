"""
ISOLATED Offline Simulation & Fake-Input Provider for WX — eWoodX.

IMPORTANT ARCHITECTURAL BOUNDARY:
This module contains ALL synthetic board measurements, simulated accidental
board bumps, and built-in sample DXF/PDF/PNG generators.

It is ONLY consulted when:
  1. `projects.ewoodx.config.design.ALLOW_SIMULATION_MODE` is True, AND
  2. The active session input mode is `"simulation"`.

When switching the app to `"live"` (or setting `ALLOW_SIMULATION_MODE = False`
for workshop deployment), ZERO functions in this module are invoked and NO
synthetic data can ever enter Prottay's `EWoodXStreamHost` or projector output.
"""

from __future__ import annotations

import copy
import io
import math
from typing import Any

import ezdxf
import fitz
from PIL import Image, ImageDraw

from projects.ewoodx.config.sensing import (
    TABLE_HEIGHT_MM,
    TABLE_WIDTH_MM,
)


def _rect_corners(
    center_x: float,
    center_y: float,
    length_mm: float,
    width_mm: float,
    angle_deg: float = 0.0,
) -> list[list[float]]:
    hx = length_mm * 0.5
    hy = width_mm * 0.5
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)

    local = [(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)]
    corners = []
    for lx, ly in local:
        wx = center_x + lx * cos_a - ly * sin_a
        wy = center_y + lx * sin_a + ly * cos_a
        corners.append([round(wx, 2), round(wy, 2)])
    return corners


def make_custom_board_measurement(
    length_mm: float = 1200.0,
    width_mm: float = 800.0,
    thickness_mm: float = 20.0,
    angle_deg: float = 0.0,
    center_x_mm: float | None = None,
    center_y_mm: float | None = None,
    timber_id: str = "SIM-BOARD-01",
    defects: list[dict[str, Any]] | None = None,
    holes_mm: list[list[list[float]]] | None = None,
) -> dict[str, Any]:
    """Generate a valid eWoodX timber measurement dictionary (simulation / JSON fallback)."""
    length_mm = max(100.0, float(length_mm))
    width_mm = max(100.0, float(width_mm))
    thickness_mm = max(0.0, float(thickness_mm))

    cx = float(TABLE_WIDTH_MM) * 0.5 if center_x_mm is None else float(center_x_mm)
    cy = float(TABLE_HEIGHT_MM) * 0.5 if center_y_mm is None else float(center_y_mm)

    corners = _rect_corners(cx, cy, length_mm, width_mm, angle_deg)
    gross_area = round(length_mm * width_mm, 2)

    return {
        "timber_id": timber_id,
        "source_image": "simulation_offline.jpg",
        "reference_frame": {
            "origin_marker_id": 1,
            "origin_mm": [0.0, 0.0, 0.0],
            "x_axis": [1.0, 0.0, 0.0],
            "y_axis": [0.0, 1.0, 0.0],
            "z_axis": [0.0, 0.0, 1.0],
            "description": "Origin at Marker 1 outer corner; +X towards Marker 0; +Y towards Marker 2.",
        },
        "length_mm": round(max(length_mm, width_mm), 2),
        "width_mm": round(min(length_mm, width_mm), 2),
        "gross_surface_area_mm2": gross_area,
        "total_hole_area_mm2": 0.0,
        "surface_area_mm2": gross_area,
        "surface_area_cm2": round(gross_area / 100.0, 2),
        "side_lengths_mm": [
            round(length_mm, 2),
            round(width_mm, 2),
            round(length_mm, 2),
            round(width_mm, 2),
        ],
        "corners_mm": corners,
        "contour_mm": corners,
        "holes_mm": holes_mm or [],
        "inner_contours_mm": holes_mm or [],
        "hole_count": len(holes_mm or []),
        "timber_thickness_mm": round(thickness_mm, 1),
        "thickness_mm": round(thickness_mm, 1),
        "thickness_source": "simulation",
        "color_rgb": {"R": 194, "G": 154, "B": 108},
        "color_hex": "#C29A6C",
        "defects": defects if defects is not None else [],
        "hand_drawn_shapes": [],
        "hand_drawn_shape_count": 0,
    }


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


def rigid_shift_measurement(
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
        flat_pts = raw_c if isinstance(raw_c[0][0], (int, float)) else [pt for poly in raw_c for pt in poly]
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


def get_builtin_board_scenarios() -> dict[str, dict[str, Any]]:
    """Return offline simulated reclaimed-timber board scenarios (respecting ArUco zones!)."""
    b1 = make_custom_board_measurement(
        length_mm=1200.0,
        width_mm=800.0,
        thickness_mm=20.0,
        angle_deg=0.0,
        timber_id="SIM-1200x800",
        defects=[{"x_mm": 640.0, "y_mm": 410.0, "label": "Knot"}],
    )

    hole_cx, hole_cy = 1040.0, 560.0
    hole_poly = [
        [
            round(hole_cx + 35.0 * math.cos(2 * math.pi * i / 16), 2),
            round(hole_cy + 25.0 * math.sin(2 * math.pi * i / 16), 2),
        ]
        for i in range(16)
    ]
    b2 = make_custom_board_measurement(
        length_mm=1100.0,
        width_mm=800.0,
        thickness_mm=30.0,
        angle_deg=5.5,
        timber_id="SIM-1100x800",
        defects=[
            {"x_mm": 720.0, "y_mm": 430.0, "label": "Knot 1"},
            {"x_mm": 1180.0, "y_mm": 660.0, "label": "Crack"},
        ],
        holes_mm=[hole_poly],
    )

    b3 = make_custom_board_measurement(
        length_mm=1500.0,
        width_mm=560.0,
        thickness_mm=40.0,
        angle_deg=0.0,
        timber_id="SIM-PLANK-1500",
        defects=[{"x_mm": 1350.0, "y_mm": 520.0, "label": "Defect"}],
    )

    b4_scrap = make_custom_board_measurement(
        length_mm=920.0,
        width_mm=660.0,
        thickness_mm=20.0,
        angle_deg=-3.5,
        timber_id="SIM-920x660",
        defects=[{"x_mm": 980.0, "y_mm": 470.0, "label": "Knot"}],
    )

    # Deliberately oversized board that overlaps ArUco markers to test physical guardrails
    b5_aruco_hit = make_custom_board_measurement(
        length_mm=1700.0,
        width_mm=960.0,
        thickness_mm=40.0,
        angle_deg=0.0,
        timber_id="SIM-OVERSIZE-ARUCO",
    )

    t_left = make_custom_board_measurement(
        length_mm=620.0,
        width_mm=700.0,
        thickness_mm=20.0,
        angle_deg=0.0,
        center_x_mm=520.0,
        center_y_mm=520.0,
        timber_id="SIM-MULTI-01",
    )
    t_right = make_custom_board_measurement(
        length_mm=620.0,
        width_mm=700.0,
        thickness_mm=20.0,
        angle_deg=-2.0,
        center_x_mm=1260.0,
        center_y_mm=520.0,
        timber_id="SIM-MULTI-02",
    )
    b6_multi = {
        "source": "simulation_multi_timber.json",
        "timber_id": "SIM-MULTI-PAIR",
        "timber_thickness_mm": 20.0,
        "thickness_mm": 20.0,
        "timbers": [t_left, t_right],
    }

    return {
        "board_1200x800": {
            "id": "board_1200x800",
            "name": "Standard board 1200 × 800 mm (20 mm)",
            "description": "Centered reclaimed board clear of all 4 corner ArUco markers.",
            "measurement": b1,
        },
        "board_1100x800_angled": {
            "id": "board_1100x800_angled",
            "name": "Angled board 1100 × 800 mm @ 5.5° (30 mm)",
            "description": "Slightly rotated board with internal hole & 30 mm green-plate thickness.",
            "measurement": b2,
        },
        "board_1500x560_plank": {
            "id": "board_1500x560_plank",
            "name": "Long plank 1500 × 560 mm (40 mm)",
            "description": "Thick 40 mm yellow-plate plank showing strong ceiling parallax.",
            "measurement": b3,
        },
        "board_920x660_scrap": {
            "id": "board_920x660_scrap",
            "name": "Short scrap 920 × 660 mm @ -3.5° (20 mm)",
            "description": "Heterogeneous reclaimed board for progressive nesting.",
            "measurement": b4_scrap,
        },
        "board_aruco_warning": {
            "id": "board_aruco_warning",
            "name": "Oversized 1700 × 960 mm (ArUco collision test)",
            "description": "Intentionally covers corner ArUco markers to test physical guardrail warnings.",
            "measurement": b5_aruco_hit,
        },
        "multi_timber_pair": {
            "id": "multi_timber_pair",
            "name": "Multi-timber pair (eWoodX timbers[])",
            "description": "Two timbers captured simultaneously in eWoodX multi-timber format.",
            "measurement": b6_multi,
        },
    }


def generate_sample_fitting_dxf() -> bytes:
    """Generate a 960 x 620 mm woodworking panel DXF (1:1 mm)."""
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    doc.layers.add("CUT", color=1)
    doc.layers.add("MILL_POCKETS", color=4)
    doc.layers.add("DRILL_HOLES", color=3)
    doc.layers.add("LABELS", color=2)
    msp = doc.modelspace()

    c, w, h = 45.0, 960.0, 620.0
    outer = [
        (c, 0), (w - c, 0), (w, c), (w, h - c),
        (w - c, h), (c, h), (0, h - c), (0, c), (c, 0),
    ]
    msp.add_lwpolyline(outer, close=True, dxfattribs={"layer": "CUT"})
    msp.add_lwpolyline([(280, 160), (680, 160), (680, 420), (280, 420)], close=True, dxfattribs={"layer": "CUT"})
    msp.add_circle((480, 290), radius=95.0, dxfattribs={"layer": "CUT"})

    for px in (90.0, 810.0):
        for py in (95.0, 465.0):
            msp.add_lwpolyline(
                [(px, py), (px + 60, py), (px + 60, py + 60), (px, py + 60)],
                close=True,
                dxfattribs={"layer": "MILL_POCKETS"},
            )
    msp.add_lwpolyline([(180, 515), (780, 515), (780, 545), (180, 545)], close=True, dxfattribs={"layer": "MILL_POCKETS"})

    for dx in (60.0, 480.0, 900.0):
        for dy in (60.0, 560.0):
            msp.add_point((dx, dy), dxfattribs={"layer": "DRILL_HOLES"})
            msp.add_circle((dx, dy), radius=10.0, dxfattribs={"layer": "DRILL_HOLES"})

    msp.add_text("PANEL A-01 (960x620mm)", dxfattribs={"layer": "LABELS", "height": 22}).set_placement((300, 65))
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8")


def generate_sample_mosaic_dxf() -> bytes:
    """Generate an oversized 2200 x 1300 mm curved table DXF (1:1 mm) for progressive nesting."""
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    doc.layers.add("CUT_OUTLINE", color=1)
    doc.layers.add("MILL_JOINERY", color=4)
    doc.layers.add("DRILL_PINS", color=3)
    doc.layers.add("LABELS", color=2)
    msp = doc.modelspace()

    outline_pts = []
    steps = 96
    for i in range(steps + 1):
        theta = 2.0 * math.pi * i / steps
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)
        rx = 1100.0 * (abs(cos_t) ** 0.72) * (1.0 if cos_t >= 0 else -1.0)
        ry = 650.0 * (abs(sin_t) ** 0.78) * (1.0 if sin_t >= 0 else -1.0)
        waist = 1.0 - 0.08 * math.exp(-((rx / 420.0) ** 2))
        outline_pts.append((1100.0 + rx, 650.0 + ry * waist))
    msp.add_lwpolyline(outline_pts, close=True, dxfattribs={"layer": "CUT_OUTLINE"})

    for cx, cy, rad in (
        (450, 360, 150),
        (1750, 360, 150),
        (450, 940, 150),
        (1750, 940, 150),
        (1100, 650, 210),
    ):
        msp.add_circle((cx, cy), radius=rad, dxfattribs={"layer": "CUT_OUTLINE"})

    msp.add_spline([(220, 650), (620, 510), (1100, 650), (1580, 790), (1980, 650)], dxfattribs={"layer": "MILL_JOINERY"})
    msp.add_spline([(220, 650), (620, 790), (1100, 650), (1580, 510), (1980, 650)], dxfattribs={"layer": "MILL_JOINERY"})

    for x_mid in (650.0, 1100.0, 1550.0):
        msp.add_lwpolyline(
            [(x_mid - 35, 190), (x_mid + 35, 190), (x_mid + 35, 1110), (x_mid - 35, 1110)],
            close=True,
            dxfattribs={"layer": "MILL_JOINERY"},
        )

    for px in (260, 820, 1380, 1940):
        for py in (220, 650, 1080):
            msp.add_point((px, py), dxfattribs={"layer": "DRILL_PINS"})
            msp.add_circle((px, py), radius=12.0, dxfattribs={"layer": "DRILL_PINS"})

    msp.add_text("ORGANIC TABLE 2200x1300mm", dxfattribs={"layer": "LABELS", "height": 30}).set_placement((760, 650))
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8")


def generate_sample_assembly_dxf() -> bytes:
    """Generate a 1600 x 900 mm timber-frame assembly DXF (1:1 mm) with angled diagonal braces."""
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    doc.layers.add("ASSEMBLY_FRAME", color=1)
    doc.layers.add("ASSEMBLY_BRACES", color=4)
    msp = doc.modelspace()

    def add_bar(cx: float, cy: float, length: float, width: float, angle_deg: float, layer: str) -> None:
        pts = _rect_corners(cx, cy, length, width, angle_deg)
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})

    add_bar(800.0, 45.0, 1600.0, 90.0, 0.0, "ASSEMBLY_FRAME")
    add_bar(800.0, 855.0, 1600.0, 90.0, 0.0, "ASSEMBLY_FRAME")
    for sx in (40.0, 560.0, 1040.0, 1560.0):
        add_bar(sx, 450.0, 720.0, 80.0, 90.0, "ASSEMBLY_FRAME")
    add_bar(800.0, 290.0, 400.0, 70.0, 0.0, "ASSEMBLY_FRAME")
    add_bar(800.0, 610.0, 400.0, 70.0, 0.0, "ASSEMBLY_FRAME")
    add_bar(300.0, 450.0, 620.0, 65.0, 38.0, "ASSEMBLY_BRACES")
    add_bar(1300.0, 450.0, 620.0, 65.0, -38.0, "ASSEMBLY_BRACES")

    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8")


def generate_sample_blueprint_pdf() -> bytes:
    """Generate an A4 landscape vector PDF (297 x 210 mm, 1:5 scale)."""
    doc = fitz.open()
    mm_to_pt = 72.0 / 25.4
    page = doc.new_page(width=297.0 * mm_to_pt, height=210.0 * mm_to_pt)
    shape = page.new_shape()
    shape.draw_rect(fitz.Rect(15 * mm_to_pt, 15 * mm_to_pt, 282 * mm_to_pt, 195 * mm_to_pt))
    shape.draw_circle(fitz.Point(85 * mm_to_pt, 105 * mm_to_pt), 38 * mm_to_pt)
    shape.draw_circle(fitz.Point(212 * mm_to_pt, 105 * mm_to_pt), 38 * mm_to_pt)
    shape.draw_line(fitz.Point(85 * mm_to_pt, 67 * mm_to_pt), fitz.Point(212 * mm_to_pt, 67 * mm_to_pt))
    shape.draw_line(fitz.Point(85 * mm_to_pt, 143 * mm_to_pt), fitz.Point(212 * mm_to_pt, 143 * mm_to_pt))
    shape.finish(color=(0.85, 0.1, 0.1), width=1.6)
    shape.commit()
    page.insert_text(
        fitz.Point(25 * mm_to_pt, 30 * mm_to_pt),
        "SAMPLE BLUEPRINT PDF (1:5 SCALE -> APPLY x5 = 1485x1050 mm)",
        fontsize=11,
        color=(0.1, 0.1, 0.1),
    )
    data = doc.tobytes()
    doc.close()
    return data


def generate_sample_sketch_png() -> bytes:
    """Generate a high-contrast woodworking stencil PNG for scale & vectorization tests."""
    w, h = 1000, 620
    img = Image.new("RGB", (w, h), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([60, 50, w - 60, h - 50], radius=55, outline=(18, 18, 18), width=10)
    draw.rounded_rectangle([140, 130, 440, 490], radius=120, outline=(18, 18, 18), width=8)
    draw.rounded_rectangle([560, 130, 860, 490], radius=120, outline=(18, 18, 18), width=8)
    for cy in (190, 310, 430):
        draw.ellipse([482, cy - 18, 518, cy + 18], outline=(18, 18, 18), width=7)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
