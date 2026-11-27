"""
Native Qt6 QPainter 2D Drafting Table & Direct Manipulation Canvas.

Faithfully matches the clean Swiss drafting sheet design:
  - Crisp pure-white drafting plane with subtle 100 mm millimeter grid
  - Bold ink-framed active board (#2 badge), hatched prior boards (#1 DONE),
    amber dashed straight Joint Cut Lines (CUT #1 · 800mm), green crosshair fiducials
  - Subtle optional physical hardware limits overlays (4 ArUco keep-out corners,
    calibrated ceiling projector FOV envelope, 3D thickness parallax vectors)
  - Magnetic board-snap alignment guides while dragging whole design (Alt bypass)
  - Direct mouse selection gizmo: move, 4-corner scale, top rotate, Del, Ctrl+Z
  - Drag & drop for DXF / PDF / Image / Board JSON files
"""

from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget

from framework.design.snap_engine import (
    SnapConfig,
    compute_board_margin_polygon,
    compute_board_snap,
)
from projects.ewoodx.app.ui.theme import (
    BORDER,
    CUT_RED,
    INK,
    MILL_TEAL,
    MUTED,
    OK_GREEN,
    TIMBER,
    WARN_AMBER,
    WHITE,
)


def _point_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-9:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


class DraftingCanvasWidget(QWidget):
    """High-DPI native 2D drafting & nesting canvas for WX — eWoodX."""

    design_translated = Signal(float, float)
    drag_preview_changed = Signal(float, float)
    cursor_world_moved = Signal(float, float)
    zoom_changed = Signal(float)
    element_selected = Signal(object)  # str | None
    element_transformed = Signal(str, float, float, float, float)  # id, dx, dy, drot, scale
    element_delete_requested = Signal(str)
    undo_requested = Signal()
    file_dropped = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAcceptDrops(True)

        self.snapshot: dict[str, Any] | None = None
        self.raster_pixmap: QPixmap | None = None
        self._raster_design_id: str | None = None

        self.show_aruco_keepout: bool = True
        self.show_projector_fov: bool = True
        self.show_parallax_vectors: bool = True

        # View camera (world mm -> widget px)
        self.zoom: float = 1.0
        self.pan_x: float = 0.0
        self.pan_y: float = 0.0
        self._user_panned: bool = False

        # Interaction drag state
        self._drag_mode: str | None = None
        self._drag_start_px: QPointF = QPointF()
        self._drag_start_world: tuple[float, float] = (0.0, 0.0)
        self._drag_last_px: QPointF = QPointF()
        self._elem_preview_dx: float = 0.0
        self._elem_preview_dy: float = 0.0
        self._elem_preview_rot: float = 0.0
        self._elem_preview_scale: float = 1.0
        self._elem_origin_center: tuple[float, float] = (0.0, 0.0)
        self._elem_start_radius: float = 1.0
        self._elem_start_angle: float = 0.0
        self._design_preview_dx: float = 0.0
        self._design_preview_dy: float = 0.0
        self._active_snap_guides: list[dict[str, Any]] = []
        self._active_snap_summary: str = ""

    # -----------------------------------------------------------------
    # State & Camera helpers
    # -----------------------------------------------------------------

    def set_snapshot(self, snapshot: dict[str, Any], raster_bytes: bytes | None = None) -> None:
        self.snapshot = snapshot
        design = snapshot.get("design")
        did = design.get("design_id") if design else None
        if did != self._raster_design_id:
            self._raster_design_id = did
            if raster_bytes:
                img = QImage.fromData(raster_bytes)
                self.raster_pixmap = QPixmap.fromImage(img) if not img.isNull() else None
            else:
                self.raster_pixmap = None
        self.update()

    def set_overlay_flags(
        self,
        show_aruco: bool = True,
        show_fov: bool = True,
        show_parallax: bool = True,
    ) -> None:
        self.show_aruco_keepout = bool(show_aruco)
        self.show_projector_fov = bool(show_fov)
        self.show_parallax_vectors = bool(show_parallax)
        self.update()

    def reset_view(self) -> None:
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self._user_panned = False
        self.zoom_changed.emit(self.zoom)
        self.update()

    def zoom_in(self) -> None:
        self.zoom = min(8.0, self.zoom * 1.2)
        self.zoom_changed.emit(self.zoom)
        self.update()

    def zoom_out(self) -> None:
        self.zoom = max(0.35, self.zoom / 1.2)
        self.zoom_changed.emit(self.zoom)
        self.update()

    # -----------------------------------------------------------------
    # Coordinate transforms (World mm <-> Widget px)
    # -----------------------------------------------------------------

    def _base_transform(self) -> tuple[float, float, float]:
        tw = 1780.0
        th = 1040.0
        min_x, max_x = 0.0, tw
        min_y, max_y = 0.0, th
        if self.snapshot:
            ws = self.snapshot.get("workspace") or {}
            tw = float(ws.get("table_width_mm", 1780.0))
            th = float(ws.get("table_height_mm", 1040.0))
            min_x, max_x = 0.0, tw
            min_y, max_y = 0.0, th
            # Gently expand framing to include mosaic designs up to 2.5x table size
            # so multi-board progressive layouts (like #1 + #2) stay centered cleanly!
            mosaic = self.snapshot.get("mosaic") or {}
            dcorners = mosaic.get("design_corners") or []
            if len(dcorners) >= 4:
                dxs = [float(pt[0]) for pt in dcorners]
                dys = [float(pt[1]) for pt in dcorners]
                dw = max(dxs) - min(dxs)
                dh = max(dys) - min(dys)
                if dw <= tw * 2.0 and dh <= th * 2.2:
                    min_x = min(min_x, min(dxs))
                    max_x = max(max_x, max(dxs))
                    min_y = min(min_y, min(dys))
                    max_y = max(max_y, max(dys))

        span_x = max(1.0, max_x - min_x)
        span_y = max(1.0, max_y - min_y)
        margin_x = 36.0
        margin_y = 54.0
        avail_w = max(80.0, self.width() - 2.0 * margin_x)
        avail_h = max(80.0, self.height() - 2.0 * margin_y)
        base_scale = min(avail_w / span_x, avail_h / span_y)
        scale = base_scale * self.zoom
        # ox, oy map world (0, th) -> screen top-left of table so world_to_screen stays exact
        cx_w = 0.5 * (min_x + max_x)
        cy_w = 0.5 * (min_y + max_y)
        ox = self.width() * 0.5 - cx_w * scale + self.pan_x
        oy = self.height() * 0.5 - (th - cy_w) * scale + self.pan_y
        return scale, ox, oy

    def world_to_screen(self, wx: float, wy: float) -> QPointF:
        scale, ox, oy = self._base_transform()
        th = float((self.snapshot or {}).get("workspace", {}).get("table_height_mm", 1040.0))
        sx = ox + wx * scale
        sy = oy + (th - wy) * scale
        return QPointF(sx, sy)

    def screen_to_world(self, sx: float, sy: float) -> tuple[float, float]:
        scale, ox, oy = self._base_transform()
        th = float((self.snapshot or {}).get("workspace", {}).get("table_height_mm", 1040.0))
        wx = (sx - ox) / max(scale, 1e-6)
        wy = th - (sy - oy) / max(scale, 1e-6)
        return (wx, wy)

    def _poly_to_qpoly(self, pts: list[list[float]], dx: float = 0.0, dy: float = 0.0) -> QPolygonF:
        return QPolygonF([self.world_to_screen(p[0] + dx, p[1] + dy) for p in pts])

    # -----------------------------------------------------------------
    # Selected element gizmo geometry
    # -----------------------------------------------------------------

    def _selected_polyline(self) -> dict[str, Any] | None:
        if not self.snapshot:
            return None
        sel_id = self.snapshot.get("selected_element_id")
        if not sel_id:
            return None
        w_design = (self.snapshot.get("mosaic") or {}).get("world_design") or {}
        for pl in w_design.get("polylines") or []:
            if pl.get("id") == sel_id:
                return pl
        return None

    def _selected_gizmo_metrics(self) -> dict[str, Any] | None:
        pl = self._selected_polyline()
        if not pl:
            return None
        pts = pl.get("points") or []
        if len(pts) < 2:
            return None
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        cx = 0.5 * (min(xs) + max(xs))
        cy = 0.5 * (min(ys) + max(ys))
        rad = math.radians(self._elem_preview_rot)
        ca, sa = math.cos(rad), math.sin(rad)
        sf = self._elem_preview_scale
        dx, dy = self._elem_preview_dx, self._elem_preview_dy

        tx_pts = []
        for x, y in pts:
            rx = (x - cx) * sf
            ry = (y - cy) * sf
            tx_pts.append([cx + rx * ca - ry * sa + dx, cy + rx * sa + ry * ca + dy])

        txs = [p[0] for p in tx_pts]
        tys = [p[1] for p in tx_pts]
        min_x, max_x = min(txs), max(txs)
        min_y, max_y = min(tys), max(tys)
        p_tl = self.world_to_screen(min_x, max_y)
        p_br = self.world_to_screen(max_x, min_y)
        rect_px = QRectF(p_tl, p_br).normalized()
        rot_knob = QPointF(rect_px.center().x(), rect_px.top() - 24.0)
        return {
            "id": pl.get("id"),
            "points_world": tx_pts,
            "center_world": (0.5 * (min_x + max_x), 0.5 * (min_y + max_y)),
            "rect_px": rect_px,
            "corners_px": [rect_px.topLeft(), rect_px.topRight(), rect_px.bottomRight(), rect_px.bottomLeft()],
            "rot_knob_px": rot_knob,
        }

    # -----------------------------------------------------------------
    # Painting (Pure Swiss White Architectural Drafting Table)
    # -----------------------------------------------------------------

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Pure white architectural canvas with edge-to-edge subtle millimeter grid
        p.fillRect(self.rect(), QColor(WHITE))
        scale, ox, oy = self._base_transform()

        grid_step_px = max(24.0, 100.0 * scale)
        p.setPen(QPen(QColor("#F0ECE4"), 1.0))
        start_x = ox % grid_step_px
        gx = start_x
        while gx < self.width():
            p.drawLine(QPointF(gx, 0), QPointF(gx, self.height()))
            gx += grid_step_px
        start_y = oy % grid_step_px
        gy = start_y
        while gy < self.height():
            p.drawLine(QPointF(0, gy), QPointF(self.width(), gy))
            gy += grid_step_px

        if not self.snapshot:
            p.end()
            return

        ws = self.snapshot.get("workspace") or {}
        tw = float(ws.get("table_width_mm", 1780.0))
        th = float(ws.get("table_height_mm", 1040.0))

        # 1. Calibrated Physical Table Surface (warm subtle parchment wash)
        tl = self.world_to_screen(0.0, th)
        br = self.world_to_screen(tw, 0.0)
        table_rect = QRectF(tl, br)

        p.fillRect(table_rect, QColor(246, 242, 234, 155))
        p.setPen(QPen(QColor("#D8D2C5"), 1.2))
        p.drawRect(table_rect)

        mono_font = QFont("Consolas", 8)
        mono_font.setBold(True)
        p.setFont(mono_font)

        # 2. Subtle Physical Limits Overlays: 4 ArUco Corner Keep-Out Zones
        phys = self.snapshot.get("physical_limits") or {}
        if self.show_aruco_keepout:
            for z in phys.get("aruco_zones") or []:
                z_tl = self.world_to_screen(z["x0"], z["y1"])
                z_br = self.world_to_screen(z["x1"], z["y0"])
                zr = QRectF(z_tl, z_br)
                occluded = bool(z.get("occluded"))
                if occluded:
                    p.fillRect(zr, QBrush(QColor(201, 51, 43, 45), Qt.BrushStyle.BDiagPattern))
                    p.setPen(QPen(QColor(CUT_RED), 1.5, Qt.PenStyle.DashLine))
                    p.drawRect(zr)
                    p.setPen(QColor(CUT_RED))
                    p.drawText(zr.adjusted(4, 3, -2, -2), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, f"M{z['marker_id']} !")
                else:
                    p.setPen(QPen(QColor("#CEC8BC"), 0.9, Qt.PenStyle.DotLine))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRect(zr)
                    p.setPen(QColor("#B0AA9E"))
                    p.drawText(zr.adjusted(3, 2, -2, -2), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, f"M{z['marker_id']}")

        # 3. Calibrated Ceiling Projector FOV Envelope (subtle hairline)
        if self.show_projector_fov:
            fov_poly = phys.get("fov_surface_polygon_mm") or phys.get("fov_table_polygon_mm") or []
            if len(fov_poly) >= 3:
                qfov = self._poly_to_qpoly(fov_poly)
                p.setPen(QPen(QColor(27, 107, 138, 120), 1.0, Qt.PenStyle.DashDotLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPolygon(qfov)

        # 4. Scanned Board & Previous Ghost Contour (after Re-Scan)
        rescan = self.snapshot.get("rescan")
        if rescan and rescan.get("prev_contours_mm"):
            p.setPen(QPen(QColor("#A39D92"), 1.2, Qt.PenStyle.DotLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            for gc in rescan["prev_contours_mm"]:
                if len(gc) >= 3:
                    p.drawPolygon(self._poly_to_qpoly(gc))

        mosaic = self.snapshot.get("mosaic") or {}
        prog = mosaic.get("progressive") or {}
        active_num = int(prog.get("active_board_number", 1))
        design = self.snapshot.get("design")

        board = self.snapshot.get("board")
        if board:
            for c in board.get("contours_mm") or []:
                if len(c) >= 3:
                    qpoly = self._poly_to_qpoly(c)
                    # Classic warm timber tint + bold #111111 ink border!
                    p.setBrush(QColor(250, 246, 238, 225))
                    p.setPen(QPen(QColor(INK), 2.4))
                    p.drawPolygon(qpoly)
            for h in board.get("holes_mm") or []:
                if len(h) >= 3:
                    p.setBrush(QColor(WHITE))
                    p.setPen(QPen(QColor(TIMBER), 1.2, Qt.PenStyle.DashLine))
                    p.drawPolygon(self._poly_to_qpoly(h))
            for d in board.get("defects") or []:
                dx_m = float(d.get("x_mm", d.get("x", 0.0)))
                dy_m = float(d.get("y_mm", d.get("y", 0.0)))
                dp = self.world_to_screen(dx_m, dy_m)
                p.setPen(QPen(QColor(WARN_AMBER), 1.6))
                p.drawLine(QPointF(dp.x() - 4.5, dp.y() - 4.5), QPointF(dp.x() + 4.5, dp.y() + 4.5))
                p.drawLine(QPointF(dp.x() - 4.5, dp.y() + 4.5), QPointF(dp.x() + 4.5, dp.y() - 4.5))

            # Crisp black #N corner tag (exact match to wx_default_startup_en.png!)
            bb = board.get("bounds") or {}
            if bb:
                bp = self.world_to_screen(bb["min_x"], bb["max_y"])
                tag_rect = QRectF(bp.x() + 4, bp.y() + 4, 28, 19)
                p.fillRect(tag_rect, QColor(INK))
                p.setPen(QColor(WHITE))
                p.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, f"#{active_num}")

            # Inner snap margin inset guide (when margin_mm > 0)
            scfg_dict = self.snapshot.get("snap_config") or {}
            snap_margin = float(scfg_dict.get("margin_mm", 0.0))
            if scfg_dict.get("enabled", True) and snap_margin > 0.1 and bb:
                mpoly = compute_board_margin_polygon(
                    board.get("contours_mm"),
                    (bb["min_x"], bb["min_y"], bb["max_x"], bb["max_y"]),
                    snap_margin,
                )
                if len(mpoly) >= 3:
                    p.setPen(QPen(QColor(MILL_TEAL), 1.1, Qt.PenStyle.DotLine))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawPolygon(self._poly_to_qpoly(mpoly))

        # 5. Subtle 3D Thickness Parallax Shift Vectors (only when significant)
        if self.show_parallax_vectors and phys.get("parallax_vectors"):
            p.setPen(QPen(QColor(27, 107, 138, 130), 1.0))
            for vec in phys["parallax_vectors"]:
                if vec.get("shift_mm", 0.0) < 1.5:
                    continue
                pf = self.world_to_screen(vec["from"][0], vec["from"][1])
                pt = self.world_to_screen(vec["to"][0], vec["to"][1])
                p.drawLine(pf, pt)
                p.drawEllipse(pt, 1.8, 1.8)

        # 6. Raster Image / PDF Overlay (if design has raster)
        tr_cfg = self.snapshot.get("transform") or {}
        if design and design.get("has_raster") and self.raster_pixmap is not None:
            sw = float(mosaic.get("scaled_width_mm", design["base_width_mm"]))
            sh = float(mosaic.get("scaled_height_mm", design["base_height_mm"]))
            ox_d = float(tr_cfg.get("offset_x_mm", 0.0)) + self._design_preview_dx
            oy_d = float(tr_cfg.get("offset_y_mm", 0.0)) + self._design_preview_dy
            rot = float(tr_cfg.get("rotation_deg", 0.0))
            cx_w = ox_d + sw * 0.5
            cy_w = oy_d + sh * 0.5
            c_px = self.world_to_screen(cx_w, cy_w)
            p.save()
            p.setOpacity(0.45)
            p.translate(c_px)
            p.rotate(-rot)
            rw_px = sw * scale
            rh_px = sh * scale
            p.drawPixmap(QRectF(-rw_px * 0.5, -rh_px * 0.5, rw_px, rh_px), self.raster_pixmap, QRectF(self.raster_pixmap.rect()))
            p.restore()

        # 7. Design Outer Frame (light reference rectangle like classic view)
        dcorners = mosaic.get("design_corners") or []
        if len(dcorners) >= 4:
            p.setPen(QPen(QColor("#CCC6BA"), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolygon(self._poly_to_qpoly(dcorners, self._design_preview_dx, self._design_preview_dy))

        # 8. Progressive Nesting Completed Regions (warm brown diagonal hatch + crisp white ✓ #1 card!)
        for cr in prog.get("completed_regions_world") or []:
            poly = cr.get("polygon_mm") or cr.get("polygon_world_mm") or []
            if len(poly) >= 3:
                qp = self._poly_to_qpoly(poly, self._design_preview_dx, self._design_preview_dy)
                p.setBrush(QBrush(QColor(156, 122, 92, 62), Qt.BrushStyle.BDiagPattern))
                p.setPen(QPen(QColor("#8C6C50"), 1.1, Qt.PenStyle.DashLine))
                p.drawPolygon(qp)
                cx = sum(pt[0] for pt in poly) / len(poly) + self._design_preview_dx
                cy = sum(pt[1] for pt in poly) / len(poly) + self._design_preview_dy
                cp = self.world_to_screen(cx, cy)
                card = QRectF(cp.x() - 36, cp.y() - 16, 72, 32)
                p.fillRect(card, QColor(WHITE))
                p.setPen(QPen(QColor("#8C6C50"), 1.0))
                p.drawRect(card)
                p.setPen(QColor(OK_GREEN))
                p.drawText(card.adjusted(0, 2, 0, -14), Qt.AlignmentFlag.AlignCenter, f"✓ #{cr.get('index', '?')}")
                bw = float(cr.get("length_mm", 0.0))
                bh = float(cr.get("width_mm", 0.0))
                if bw > 0 and bh > 0:
                    small_f = QFont("Consolas", 7)
                    p.setFont(small_f)
                    p.setPen(QColor(MUTED))
                    p.drawText(card.adjusted(0, 16, 0, -2), Qt.AlignmentFlag.AlignCenter, f"{bw:.0f}×{bh:.0f}")
                    p.setFont(mono_font)

        # Trim offcuts (subtle warm amber hatch)
        for trim_entry in prog.get("overlap_trim_polygons") or []:
            trim_poly = trim_entry.get("polygon_mm", []) if isinstance(trim_entry, dict) else trim_entry
            if len(trim_poly) >= 3:
                qt = self._poly_to_qpoly(trim_poly)
                p.setBrush(QBrush(QColor(217, 130, 11, 38), Qt.BrushStyle.BDiagPattern))
                p.setPen(QPen(QColor(WARN_AMBER), 0.9, Qt.PenStyle.DotLine))
                p.drawPolygon(qt)

        # 9. Master Design Polylines (crisp color-coded geometry across full design!)
        sel_id = self.snapshot.get("selected_element_id")
        w_design = mosaic.get("world_design") or {}
        for pl in w_design.get("polylines") or []:
            pts = pl.get("points") or []
            if len(pts) < 2:
                continue
            is_sel = pl.get("id") == sel_id
            if is_sel and self._drag_mode in ("elem_move", "elem_scale", "elem_rotate"):
                continue
            role = pl.get("role", "cut")
            if is_sel:
                color = QColor(INK)
                width = 2.4
            elif role == "mill":
                color = QColor(MILL_TEAL)
                width = 1.4
            elif role == "reference":
                color = QColor("#B0A99B")
                width = 1.0
            else:
                color = QColor(CUT_RED)
                width = 1.4
            p.setPen(QPen(color, width))
            path = QPainterPath()
            p0 = self.world_to_screen(pts[0][0] + self._design_preview_dx, pts[0][1] + self._design_preview_dy)
            path.moveTo(p0)
            for pt in pts[1:]:
                path.lineTo(self.world_to_screen(pt[0] + self._design_preview_dx, pt[1] + self._design_preview_dy))
            p.drawPath(path)

        # Active board projected geometry (stronger weight inside board)
        proj_geo = mosaic.get("projection_geometry") or {}
        p.setPen(QPen(QColor(MILL_TEAL), 2.0))
        for poly in proj_geo.get("mill_geo") or []:
            if len(poly) >= 2:
                p.drawPolyline(self._poly_to_qpoly(poly, self._design_preview_dx, self._design_preview_dy))

        p.setPen(QPen(QColor(CUT_RED), 2.1))
        for poly in proj_geo.get("cut_geo") or []:
            if len(poly) >= 2:
                p.drawPolyline(self._poly_to_qpoly(poly, self._design_preview_dx, self._design_preview_dy))

        # Straight Joint Cut Lines (classic bold AMBER dashed line + amber pill!)
        for jc in proj_geo.get("joint_cut_lines") or []:
            jpts = jc.get("points") or []
            if len(jpts) >= 2:
                p.setPen(QPen(QColor(WARN_AMBER), 3.0, Qt.PenStyle.DashLine))
                p.drawPolyline(self._poly_to_qpoly(jpts, self._design_preview_dx, self._design_preview_dy))
                mid = jpts[len(jpts) // 2]
                mp = self.world_to_screen(mid[0] + self._design_preview_dx, mid[1] + self._design_preview_dy)
                lbl = jc.get("label") or f"CUT · {jc.get('length_mm', 0):.0f}mm"
                lw = max(84, len(lbl) * 6 + 16)
                rect_lbl = QRectF(mp.x() - lw * 0.5, mp.y() - 10, lw, 19)
                p.fillRect(rect_lbl, QColor(WARN_AMBER))
                p.setPen(QColor(WHITE))
                p.drawText(rect_lbl, Qt.AlignmentFlag.AlignCenter, lbl)

        # Drill Points & Registration Fiducials (classic green crosshairs with M1-A pills!)
        p.setPen(QPen(QColor(OK_GREEN), 1.6))
        for pt in proj_geo.get("points_geo") or []:
            sp = self.world_to_screen(pt[0] + self._design_preview_dx, pt[1] + self._design_preview_dy)
            p.drawEllipse(sp, 4.0, 4.0)
            p.drawLine(QPointF(sp.x() - 7, sp.y()), QPointF(sp.x() + 7, sp.y()))
            p.drawLine(QPointF(sp.x(), sp.y() - 7), QPointF(sp.x(), sp.y() + 7))

        for fid in prog.get("registration_markers") or []:
            pos = fid.get("pos") or fid.get("pos_mm")
            if pos and len(pos) >= 2:
                fp = self.world_to_screen(pos[0] + self._design_preview_dx, pos[1] + self._design_preview_dy)
                p.setPen(QPen(QColor(OK_GREEN), 1.8))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(fp, 7.0, 7.0)
                p.drawLine(QPointF(fp.x() - 10, fp.y()), QPointF(fp.x() + 10, fp.y()))
                p.drawLine(QPointF(fp.x(), fp.y() - 10), QPointF(fp.x(), fp.y() + 10))
                flbl = str(fid.get("label", fid.get("id", "")))
                if flbl:
                    fr = QRectF(fp.x() + 9, fp.y() - 15, max(34, len(flbl) * 6 + 10), 15)
                    p.fillRect(fr, QColor(OK_GREEN))
                    p.setPen(QColor(WHITE))
                    p.drawText(fr, Qt.AlignmentFlag.AlignCenter, flbl)

        # 10. Selected Element Interactive Gizmo (classic amber highlight + dashed box + corner squares + top circle!)
        gizmo = self._selected_gizmo_metrics()
        if gizmo:
            p.setPen(QPen(QColor(WARN_AMBER), 4.0))
            p.drawPolyline(self._poly_to_qpoly(gizmo["points_world"]))
            p.setPen(QPen(QColor(INK), 2.0))
            p.drawPolyline(self._poly_to_qpoly(gizmo["points_world"]))

            p.setPen(QPen(QColor(INK), 1.2, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(gizmo["rect_px"])

            # Center crosshair
            cpx = gizmo["rect_px"].center()
            p.setPen(QPen(QColor(MUTED), 1.0))
            p.drawLine(QPointF(cpx.x() - 5, cpx.y()), QPointF(cpx.x() + 5, cpx.y()))
            p.drawLine(QPointF(cpx.x(), cpx.y() - 5), QPointF(cpx.x(), cpx.y() + 5))

            # Rotate stem + knob
            top_mid = QPointF(gizmo["rect_px"].center().x(), gizmo["rect_px"].top())
            rk = gizmo["rot_knob_px"]
            p.setPen(QPen(QColor(INK), 1.4))
            p.drawLine(top_mid, rk)
            p.setBrush(QColor(WHITE))
            p.drawEllipse(rk, 6.0, 6.0)
            # 4 Corner scale squares
            for c_px in gizmo["corners_px"]:
                r_sq = QRectF(c_px.x() - 4.5, c_px.y() - 4.5, 9.0, 9.0)
                p.fillRect(r_sq, QColor(WHITE))
                p.drawRect(r_sq)

        # 11. Live Magnetic Board-Snap Alignment Guides & Badge
        if self._active_snap_guides:
            for g in self._active_snap_guides:
                gpts = g.get("points") or []
                if len(gpts) == 2:
                    kind = g.get("kind", "edge")
                    gcol = QColor(CUT_RED if kind == "prior" else MILL_TEAL)
                    style = Qt.PenStyle.DashLine if kind == "center" else Qt.PenStyle.SolidLine
                    p.setPen(QPen(gcol, 2.0, style))
                    p.drawLine(
                        self.world_to_screen(gpts[0][0], gpts[0][1]),
                        self.world_to_screen(gpts[1][0], gpts[1][1]),
                    )
            if self._active_snap_summary:
                badge_w = max(145, len(self._active_snap_summary) * 7 + 22)
                badge_rect = QRectF(self.width() * 0.5 - badge_w * 0.5, 14, badge_w, 24)
                p.fillRect(badge_rect, QColor(INK))
                p.setPen(QColor(WHITE))
                p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, self._active_snap_summary)

        # 12. Clean Empty State Cue
        if not design:
            center_rect = QRectF(self.width() * 0.5 - 165, self.height() * 0.5 - 34, 330, 68)
            p.fillRect(center_rect, QColor(255, 255, 255, 238))
            p.setPen(QPen(QColor(BORDER), 1.0))
            p.drawRect(center_rect)
            f_title = QFont("Segoe UI", 12)
            f_title.setBold(True)
            p.setFont(f_title)
            p.setPen(QColor(INK))
            p.drawText(center_rect.adjusted(0, 10, 0, -24), Qt.AlignmentFlag.AlignCenter, "Drop or Upload a Design")
            f_sub = QFont("Segoe UI", 9)
            p.setFont(f_sub)
            p.setPen(QColor(MUTED))
            p.drawText(center_rect.adjusted(0, 36, 0, -8), Qt.AlignmentFlag.AlignCenter, "DXF (1:1 mm) · PDF (1:1 or scaled) · PNG / JPG")

        p.end()

    # -----------------------------------------------------------------
    # Mouse & Keyboard Interaction
    # -----------------------------------------------------------------

    def _hit_test_polyline(self, wx: float, wy: float) -> str | None:
        if not self.snapshot:
            return None
        scale, _, _ = self._base_transform()
        tol_mm = max(8.0, 10.0 / max(scale, 1e-4))
        w_design = (self.snapshot.get("mosaic") or {}).get("world_design") or {}
        best_id: str | None = None
        best_dist = tol_mm
        for pl in w_design.get("polylines") or []:
            pts = pl.get("points") or []
            for i in range(len(pts) - 1):
                d = _point_seg_dist(wx, wy, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
                if d < best_dist:
                    best_dist = d
                    best_id = pl.get("id")
        return best_id

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.setFocus()
        pos = event.position()
        wx, wy = self.screen_to_world(pos.x(), pos.y())
        self._drag_start_px = pos
        self._drag_last_px = pos
        self._drag_start_world = (wx, wy)

        if event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self._drag_mode = "pan_view"
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        gizmo = self._selected_gizmo_metrics()
        if gizmo:
            if math.hypot(pos.x() - gizmo["rot_knob_px"].x(), pos.y() - gizmo["rot_knob_px"].y()) <= 11.0:
                self._drag_mode = "elem_rotate"
                self._elem_origin_center = gizmo["center_world"]
                self._elem_start_angle = math.degrees(
                    math.atan2(wy - self._elem_origin_center[1], wx - self._elem_origin_center[0])
                )
                return
            for c_px in gizmo["corners_px"]:
                if math.hypot(pos.x() - c_px.x(), pos.y() - c_px.y()) <= 10.0:
                    self._drag_mode = "elem_scale"
                    self._elem_origin_center = gizmo["center_world"]
                    self._elem_start_radius = max(
                        5.0,
                        math.hypot(wx - self._elem_origin_center[0], wy - self._elem_origin_center[1]),
                    )
                    return
            if gizmo["rect_px"].contains(pos):
                self._drag_mode = "elem_move"
                self._elem_origin_center = gizmo["center_world"]
                return

        hit_id = self._hit_test_polyline(wx, wy)
        if hit_id is not None:
            self.element_selected.emit(hit_id)
            self._drag_mode = None
            return

        if self.snapshot and self.snapshot.get("selected_element_id") is not None:
            self.element_selected.emit(None)

        tr_cfg = (self.snapshot or {}).get("transform") or {}
        if (self.snapshot or {}).get("design") and not tr_cfg.get("locked_to_board", False):
            self._drag_mode = "move_design"
        else:
            self._drag_mode = "pan_view"

    def _evaluate_live_snap(self, raw_dx: float, raw_dy: float, bypass: bool = False) -> tuple[float, float]:
        if bypass or not self.snapshot:
            self._active_snap_guides = []
            self._active_snap_summary = ""
            return raw_dx, raw_dy

        board = self.snapshot.get("board")
        mosaic = self.snapshot.get("mosaic") or {}
        corners = mosaic.get("design_corners") or []
        scfg_raw = self.snapshot.get("snap_config") or {}
        if not board or not corners or not scfg_raw.get("enabled", True):
            self._active_snap_guides = []
            self._active_snap_summary = ""
            return raw_dx, raw_dy

        bb = board["bounds"]
        cfg = SnapConfig(
            enabled=bool(scfg_raw.get("enabled", True)),
            snap_edges=bool(scfg_raw.get("snap_edges", True)),
            snap_center=bool(scfg_raw.get("snap_center", True)),
            snap_prior_boards=bool(scfg_raw.get("snap_prior_boards", True)),
            snap_angle=bool(scfg_raw.get("snap_angle", True)),
            threshold_mm=float(scfg_raw.get("threshold_mm", 18.0)),
            margin_mm=float(scfg_raw.get("margin_mm", 0.0)),
        )
        prog = mosaic.get("progressive") or {}
        m_cfg = self.snapshot.get("mosaic_config") or {}
        res = compute_board_snap(
            raw_dx_mm=raw_dx,
            raw_dy_mm=raw_dy,
            design_corners_world=corners,
            board_contours_mm=board.get("contours_mm"),
            board_bounds=(bb["min_x"], bb["min_y"], bb["max_x"], bb["max_y"]),
            snap_cfg=cfg,
            completed_regions_world=prog.get("completed_regions_world"),
            overlap_mm=float(m_cfg.get("overlap_mm", 0.0)),
        )
        self._active_snap_guides = res["guides"]
        self._active_snap_summary = res["summary"]
        return res["dx_mm"], res["dy_mm"]

    def preview_design_drag_snap(self, raw_dx: float, raw_dy: float) -> dict[str, Any]:
        dx, dy = self._evaluate_live_snap(raw_dx, raw_dy, bypass=False)
        self._design_preview_dx = dx
        self._design_preview_dy = dy
        self.drag_preview_changed.emit(dx, dy)
        self.update()
        return {"dx_mm": dx, "dy_mm": dy, "summary": self._active_snap_summary, "guides": list(self._active_snap_guides)}

    def clear_drag_preview(self) -> None:
        self._design_preview_dx = 0.0
        self._design_preview_dy = 0.0
        self._active_snap_guides = []
        self._active_snap_summary = ""
        self.drag_preview_changed.emit(0.0, 0.0)
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        wx, wy = self.screen_to_world(pos.x(), pos.y())
        self.cursor_world_moved.emit(wx, wy)

        if self._drag_mode == "pan_view":
            self.pan_x += pos.x() - self._drag_last_px.x()
            self.pan_y += pos.y() - self._drag_last_px.y()
            self._drag_last_px = pos
            self._user_panned = True
            self.update()
        elif self._drag_mode == "move_design":
            raw_dx = wx - self._drag_start_world[0]
            raw_dy = wy - self._drag_start_world[1]
            bypass = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
            sdx, sdy = self._evaluate_live_snap(raw_dx, raw_dy, bypass=bypass)
            self._design_preview_dx = sdx
            self._design_preview_dy = sdy
            self.drag_preview_changed.emit(sdx, sdy)
            self.update()
        elif self._drag_mode == "elem_move":
            self._elem_preview_dx = wx - self._drag_start_world[0]
            self._elem_preview_dy = wy - self._drag_start_world[1]
            self.update()
        elif self._drag_mode == "elem_scale":
            cx, cy = self._elem_origin_center
            cur_r = max(2.0, math.hypot(wx - cx, wy - cy))
            self._elem_preview_scale = max(0.1, min(10.0, cur_r / self._elem_start_radius))
            self.update()
        elif self._drag_mode == "elem_rotate":
            cx, cy = self._elem_origin_center
            cur_ang = math.degrees(math.atan2(wy - cy, wx - cx))
            self._elem_preview_rot = cur_ang - self._elem_start_angle
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        mode = self._drag_mode
        self._drag_mode = None
        if mode == "move_design":
            dx, dy = self._design_preview_dx, self._design_preview_dy
            self._design_preview_dx = 0.0
            self._design_preview_dy = 0.0
            self._active_snap_guides = []
            self._active_snap_summary = ""
            self.drag_preview_changed.emit(0.0, 0.0)
            if abs(dx) > 0.5 or abs(dy) > 0.5:
                self.design_translated.emit(dx, dy)
            else:
                self.update()
        elif mode in ("elem_move", "elem_scale", "elem_rotate"):
            sel_id = (self.snapshot or {}).get("selected_element_id")
            dx, dy = self._elem_preview_dx, self._elem_preview_dy
            rot, sf = self._elem_preview_rot, self._elem_preview_scale
            self._elem_preview_dx = 0.0
            self._elem_preview_dy = 0.0
            self._elem_preview_rot = 0.0
            self._elem_preview_scale = 1.0
            if sel_id and (abs(dx) > 0.5 or abs(dy) > 0.5 or abs(rot) > 0.2 or abs(sf - 1.0) > 0.005):
                self.element_transformed.emit(sel_id, dx, dy, rot, sf)
            else:
                self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self.reset_view()

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.15 if delta > 0 else 1.0 / 1.15
        self.zoom = max(0.35, min(8.0, self.zoom * factor))
        self.zoom_changed.emit(self.zoom)
        self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            sel_id = (self.snapshot or {}).get("selected_element_id")
            if sel_id:
                self.element_delete_requested.emit(sel_id)
                return
        if event.key() == Qt.Key.Key_Z and (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.undo_requested.emit()
            return
        if event.key() == Qt.Key.Key_Escape:
            if (self.snapshot or {}).get("selected_element_id"):
                self.element_selected.emit(None)
                return
        super().keyPressEvent(event)

    # -----------------------------------------------------------------
    # Drag & Drop
    # -----------------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if urls:
            local = urls[0].toLocalFile()
            if local:
                self.file_dropped.emit(local)
