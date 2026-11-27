"""
Native Dark-Field Live Projector Preview & Fullscreen Monitor-2 Output.

Matches the classic Split-View right pane:
  - Pure pitch-black (#0D0D0D) high-DPI vector canvas showing exact active board
    outline (#FFFFFF), cut lines (#E5484D), mill lines (#4CC3F7), amber dashed
    straight Joint Cut Lines + hatched trim offcut zone, green registration
    crosshairs (M1-A, M1-B), and live drag sync at 60fps.
  - One-click switch to Calibrated OpenCV Beam view (Prottay's ProjectorGeometry
    with 3D thickness parallax from (920, 50, 2300 mm)).
  - One-click fullscreen pop-out directly onto extended Monitor 2
    `(PROJECTOR_SCREEN_ORIGIN_X, PROJECTOR_SCREEN_ORIGIN_Y)` with strict blanking.
"""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from projects.ewoodx.config import (
    PROJECTOR_HEIGHT,
    PROJECTOR_SCREEN_ORIGIN_X,
    PROJECTOR_SCREEN_ORIGIN_Y,
    PROJECTOR_WIDTH,
)
from projects.ewoodx.app.i18n import tr
from projects.ewoodx.operations.design.physical_limits import load_active_projector_geometry
from projects.ewoodx.operations.projection.projector_renderer import ProjectorRenderer


def render_projector_bgr_frame(snapshot: dict[str, Any]) -> tuple[np.ndarray, bool]:
    """Render exact BGR OpenCV projector image using Prottay's native ProjectorRenderer."""
    ws = snapshot.get("workspace") or {}
    tw = float(ws.get("table_width_mm", 1780.0))
    th = float(ws.get("table_height_mm", 1040.0))
    geom, is_cal, _ = load_active_projector_geometry(tw, th)

    pdisp = snapshot.get("projector_display") or {}
    if pdisp.get("blanked", False):
        return np.zeros((int(PROJECTOR_HEIGHT), int(PROJECTOR_WIDTH), 3), dtype=np.uint8), is_cal

    renderer = ProjectorRenderer(geometry=geom)
    renderer.offset_x_mm = float(pdisp.get("fine_offset_x_mm", 0.0))
    renderer.offset_y_mm = float(pdisp.get("fine_offset_y_mm", 0.0))
    renderer.show_hud = bool(pdisp.get("show_hud", True))

    payload = snapshot.get("ewoodx_payload") or {}
    thickness_mm = float(payload.get("thickness_mm", 0.0) or 0.0)
    stream_ok = bool((snapshot.get("stream") or {}).get("connected", False))
    pkt = int((snapshot.get("stream") or {}).get("published_frames", 0))

    frame = renderer.render(
        data=payload,
        is_connected=stream_ok,
        packet_count=pkt,
        thickness_mm=thickness_mm,
    )

    if pdisp.get("mirror_x", False):
        frame = cv2.flip(frame, 1)
    if pdisp.get("mirror_y", False):
        frame = cv2.flip(frame, 0)
    return frame, is_cal


def _bgr_to_pixmap(frame_bgr: np.ndarray) -> QPixmap:
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    h, w, ch = rgb.shape
    qimg = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(qimg)


class FullscreenProjectorWindow(QWidget):
    """Frameless native Qt window positioned directly on the ceiling projector monitor."""

    closed = Signal()

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("WX — Ceiling Projector Output")
        self.setStyleSheet("background-color: #000000;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.lbl = QLabel()
        self.lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl.setStyleSheet("background-color: #000000;")
        lay.addWidget(self.lbl)
        self.setGeometry(
            int(PROJECTOR_SCREEN_ORIGIN_X),
            int(PROJECTOR_SCREEN_ORIGIN_Y),
            int(PROJECTOR_WIDTH),
            int(PROJECTOR_HEIGHT),
        )

    def update_pixmap(self, pm: QPixmap) -> None:
        self.lbl.setPixmap(
            pm.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        )

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        self.closed.emit()
        super().closeEvent(event)


class DarkVectorProjectorCanvas(QWidget):
    """High-DPI pure pitch-black (#0D0D0D) live vector preview matching the classic Split right pane."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.snapshot: dict[str, Any] | None = None
        self.render_mode: str = "vector"  # "vector" | "calibrated"
        self.calibrated_pixmap: QPixmap | None = None
        self.drag_dx: float = 0.0
        self.drag_dy: float = 0.0
        self.setMinimumSize(280, 240)

    def set_snapshot(self, snapshot: dict[str, Any], cal_pixmap: QPixmap | None = None) -> None:
        self.snapshot = snapshot
        if cal_pixmap is not None:
            self.calibrated_pixmap = cal_pixmap
        self.update()

    def set_drag_preview(self, dx: float, dy: float) -> None:
        self.drag_dx = float(dx)
        self.drag_dy = float(dy)
        self.update()

    def set_render_mode(self, mode: str) -> None:
        self.render_mode = mode
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#0D0D0D"))

        if not self.snapshot:
            p.end()
            return

        if self.render_mode == "calibrated" and self.calibrated_pixmap is not None:
            pm = self.calibrated_pixmap.scaled(
                max(10, self.width() - 24),
                max(10, self.height() - 24),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (self.width() - pm.width()) * 0.5
            y = (self.height() - pm.height()) * 0.5
            p.drawPixmap(QPointF(x, y), pm)
            p.end()
            return

        ws = self.snapshot.get("workspace") or {}
        tw = float(ws.get("table_width_mm", 1780.0))
        th = float(ws.get("table_height_mm", 1040.0))

        margin_x = 28.0
        margin_y = 48.0
        avail_w = max(80.0, self.width() - 2.0 * margin_x)
        avail_h = max(80.0, self.height() - 2.0 * margin_y)
        scale = min(avail_w / max(1.0, tw), avail_h / max(1.0, th))
        ox = (self.width() - tw * scale) * 0.5
        oy = (self.height() - th * scale) * 0.5

        def w2s(wx: float, wy: float) -> QPointF:
            return QPointF(ox + wx * scale, oy + (th - wy) * scale)

        def to_qpoly(pts: list[list[float]], dx: float = 0.0, dy: float = 0.0) -> QPolygonF:
            return QPolygonF([w2s(pt[0] + dx, pt[1] + dy) for pt in pts])

        # Subtle dark table frame
        trect = QRectF(w2s(0.0, th), w2s(tw, 0.0))
        p.fillRect(trect, QColor("#111111"))
        p.setPen(QPen(QColor("#242424"), 1.0))
        p.drawRect(trect)

        mono = QFont("Consolas", 8)
        mono.setBold(True)
        p.setFont(mono)

        mosaic = self.snapshot.get("mosaic") or {}
        prog = mosaic.get("progressive") or {}
        active_num = int(prog.get("active_board_number", 1))
        board = self.snapshot.get("board")

        # 1. Trim offcut zone (dark amber diagonal hatch on active board!)
        for trim_entry in prog.get("overlap_trim_polygons") or []:
            trim_poly = trim_entry.get("polygon_mm", []) if isinstance(trim_entry, dict) else trim_entry
            if len(trim_poly) >= 3:
                p.setBrush(QBrush(QColor(217, 130, 11, 55), Qt.BrushStyle.BDiagPattern))
                p.setPen(QPen(QColor("#8C5810"), 0.8, Qt.PenStyle.DotLine))
                p.drawPolygon(to_qpoly(trim_poly))

        # 2. Active Board crisp white contour (#FFFFFF) + #N tag
        if board:
            for c in board.get("contours_mm") or []:
                if len(c) >= 3:
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setPen(QPen(QColor("#FFFFFF"), 1.6))
                    p.drawPolygon(to_qpoly(c))
            for h in board.get("holes_mm") or []:
                if len(h) >= 3:
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setPen(QPen(QColor("#777777"), 1.1))
                    p.drawPolygon(to_qpoly(h))
            bb = board.get("bounds") or {}
            if bb:
                bp = w2s(bb["min_x"], bb["max_y"])
                p.setPen(QColor("#BDBDBD"))
                p.drawText(QPointF(bp.x() - 20, bp.y() + 14), f"#{active_num}")

        # 3. Projected Mill Lines (bright cyan-blue)
        proj_geo = mosaic.get("projection_geometry") or {}
        p.setPen(QPen(QColor("#4CC3F7"), 1.9))
        for poly in proj_geo.get("mill_geo") or []:
            if len(poly) >= 2:
                p.drawPolyline(to_qpoly(poly, self.drag_dx, self.drag_dy))

        # 4. Projected Cut Lines (vibrant crimson red)
        p.setPen(QPen(QColor("#E5484D"), 2.0))
        for poly in proj_geo.get("cut_geo") or []:
            if len(poly) >= 2:
                p.drawPolyline(to_qpoly(poly, self.drag_dx, self.drag_dy))

        # 5. Straight Joint Cut Lines (amber dashed + bold amber pill!)
        for jc in proj_geo.get("joint_cut_lines") or []:
            jpts = jc.get("points") or []
            if len(jpts) >= 2:
                p.setPen(QPen(QColor("#F59E0B"), 2.8, Qt.PenStyle.DashLine))
                p.drawPolyline(to_qpoly(jpts, self.drag_dx, self.drag_dy))
                mid = jpts[len(jpts) // 2]
                mp = w2s(mid[0] + self.drag_dx, mid[1] + self.drag_dy)
                lbl = jc.get("label") or f"CUT · {jc.get('length_mm', 0):.0f}mm"
                lw = max(84, len(lbl) * 6 + 16)
                rect_lbl = QRectF(mp.x() - lw * 0.5, mp.y() - 10, lw, 19)
                p.fillRect(rect_lbl, QColor("#E29518"))
                p.setPen(QColor("#111111"))
                p.drawText(rect_lbl, Qt.AlignmentFlag.AlignCenter, lbl)

        # 6. Drill Points & Fiducial Crosshairs (emerald green)
        p.setPen(QPen(QColor("#34D399"), 1.6))
        for pt in proj_geo.get("points_geo") or []:
            sp = w2s(pt[0] + self.drag_dx, pt[1] + self.drag_dy)
            p.drawEllipse(sp, 4.0, 4.0)
            p.drawLine(QPointF(sp.x() - 7, sp.y()), QPointF(sp.x() + 7, sp.y()))
            p.drawLine(QPointF(sp.x(), sp.y() - 7), QPointF(sp.x(), sp.y() + 7))

        for fid in prog.get("registration_markers") or []:
            pos = fid.get("pos") or fid.get("pos_mm")
            if pos and len(pos) >= 2:
                fp = w2s(pos[0] + self.drag_dx, pos[1] + self.drag_dy)
                p.setPen(QPen(QColor("#34D399"), 1.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(fp, 6.5, 6.5)
                p.drawLine(QPointF(fp.x() - 9, fp.y()), QPointF(fp.x() + 9, fp.y()))
                p.drawLine(QPointF(fp.x(), fp.y() - 9), QPointF(fp.x(), fp.y() + 9))
                flbl = str(fid.get("label", fid.get("id", "")))
                if flbl:
                    p.setPen(QColor("#D1FAE5"))
                    p.drawText(QPointF(fp.x() + 8, fp.y() - 4), flbl)

        # 7. Labels from CAD (subtle white, skipping duplicates already drawn by badges)
        p.setPen(QColor("#CCCCCC"))
        for lb in proj_geo.get("labels") or []:
            pos = lb.get("pos")
            txt = str(lb.get("text") or "").strip()
            if not pos or not txt:
                continue
            if txt.startswith("#") or txt.upper().startswith("CUT"):
                continue
            lp = w2s(pos[0] + self.drag_dx, pos[1] + self.drag_dy)
            p.drawText(lp, txt[:36])

        # 8. Subtle Live vs Blanked status pill bottom-right
        pdisp = self.snapshot.get("projector_display") or {}
        blanked = bool(pdisp.get("blanked", True))
        stat_txt = "STANDBY · PRESS SEND" if blanked else "LIVE OUTPUT"
        sw = 132 if blanked else 88
        sr = QRectF(self.width() - sw - 14, self.height() - 32, sw, 20)
        p.fillRect(sr, QColor(28, 28, 28, 220) if blanked else QColor(201, 51, 43, 225))
        p.setPen(QColor("#9E9E9E" if blanked else "#FFFFFF"))
        p.drawText(sr, Qt.AlignmentFlag.AlignCenter, stat_txt)

        p.end()


class ProjectorPreviewWidget(QWidget):
    """Dark-field ceiling-projector preview (used in both Split right pane and full Projector tab)."""

    toggle_blank_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.lang = "en"
        self.snapshot: dict[str, Any] | None = None
        self._last_pixmap: QPixmap | None = None
        self._popout: FullscreenProjectorWindow | None = None

        self.setStyleSheet("background-color: #0D0D0D;")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.canvas = DarkVectorProjectorCanvas(self)
        root.addWidget(self.canvas, stretch=1)

        # Floating top-left badge (PROJECTOR · #2 · 91% FIT)
        self.badge_pill = QFrame(self)
        self.badge_pill.setObjectName("FloatingPillDark")
        blay = QHBoxLayout(self.badge_pill)
        blay.setContentsMargins(10, 5, 10, 5)
        self.badge_lbl = QLabel("PROJECTOR · READY")
        self.badge_lbl.setStyleSheet(
            "color: #E5E5E5; background: transparent; border: none; "
            "font-family: 'Consolas', monospace; font-size: 11px; font-weight: 700; letter-spacing: 0.8px;"
        )
        blay.addWidget(self.badge_lbl)

        # Floating top-right subtle dark tool controls (Vector / Calibrated + Monitor 2)
        self.ctrl_box = QWidget(self)
        self.ctrl_box.setStyleSheet("background: transparent;")
        clay = QHBoxLayout(self.ctrl_box)
        clay.setContentsMargins(0, 0, 0, 0)
        clay.setSpacing(4)

        self.btn_mode = QPushButton("Vector")
        self.btn_mode.setProperty("role", "tool_dark")
        self.btn_mode.setProperty("active", True)
        self.btn_mode.clicked.connect(self._toggle_render_mode)

        self.popout_btn = QPushButton("Monitor 2")
        self.popout_btn.setProperty("role", "tool_dark")
        self.popout_btn.clicked.connect(self._toggle_popout)

        clay.addWidget(self.btn_mode)
        clay.addWidget(self.popout_btn)

        self.retranslate("en")

    def retranslate(self, lang: str) -> None:
        self.lang = lang
        self._sync_overlays()

    def _layout_floating(self) -> None:
        self.badge_pill.adjustSize()
        self.badge_pill.move(14, 12)
        self.ctrl_box.adjustSize()
        self.ctrl_box.move(max(14, self.width() - self.ctrl_box.width() - 14), 12)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_floating()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._layout_floating()

    def _toggle_render_mode(self) -> None:
        new_mode = "calibrated" if self.canvas.render_mode == "vector" else "vector"
        self.canvas.set_render_mode(new_mode)
        if new_mode == "calibrated" and self.snapshot is not None:
            frame_bgr, _ = render_projector_bgr_frame(self.snapshot)
            self._last_pixmap = _bgr_to_pixmap(frame_bgr)
            self.canvas.set_snapshot(self.snapshot, cal_pixmap=self._last_pixmap)
        self._sync_overlays()

    def _sync_overlays(self) -> None:
        is_vec = self.canvas.render_mode == "vector"
        self.btn_mode.setText(tr(self.lang, "proj_mode_vec" if is_vec else "proj_mode_beam"))
        self.btn_mode.setProperty("active", not is_vec)
        self.btn_mode.style().unpolish(self.btn_mode)
        self.btn_mode.style().polish(self.btn_mode)

        if self._popout is not None and self._popout.isVisible():
            self.popout_btn.setText(tr(self.lang, "proj_close_popout"))
            self.popout_btn.setProperty("active", True)
        else:
            self.popout_btn.setText(tr(self.lang, "proj_popout"))
            self.popout_btn.setProperty("active", False)
        self.popout_btn.style().unpolish(self.popout_btn)
        self.popout_btn.style().polish(self.popout_btn)

        snap = self.snapshot or {}
        mosaic = snap.get("mosaic") or {}
        prog = mosaic.get("progressive") or {}
        mat = prog.get("material_stats") or {}
        if snap.get("design"):
            num = int(prog.get("active_board_number", 1))
            fit = float(mat.get("utilization_pct", 0.0))
            self.badge_lbl.setText(tr(self.lang, "proj_badge", num=num, fit=fit))
        else:
            self.badge_lbl.setText(tr(self.lang, "proj_badge_empty"))
        self._layout_floating()

    def set_drag_preview(self, dx: float, dy: float) -> None:
        self.canvas.set_drag_preview(dx, dy)

    def set_snapshot(self, snapshot: dict[str, Any]) -> None:
        self.snapshot = snapshot
        cal_pm = None
        # Only render heavy OpenCV projector bitmap if Calibrated view or Monitor-2 popout is active!
        if self.canvas.render_mode == "calibrated" or (self._popout is not None and self._popout.isVisible()):
            frame_bgr, _ = render_projector_bgr_frame(snapshot)
            cal_pm = _bgr_to_pixmap(frame_bgr)
            self._last_pixmap = cal_pm
            if self._popout is not None and self._popout.isVisible():
                self._popout.update_pixmap(cal_pm)

        self.canvas.set_snapshot(snapshot, cal_pixmap=cal_pm)
        self._sync_overlays()

    def _toggle_popout(self) -> None:
        if self._popout is not None and self._popout.isVisible():
            self._popout.close()
            self._popout = None
        else:
            self._popout = FullscreenProjectorWindow()
            self._popout.closed.connect(self._on_popout_closed)
            self._popout.show()
            if self.snapshot is not None:
                frame_bgr, _ = render_projector_bgr_frame(self.snapshot)
                self._last_pixmap = _bgr_to_pixmap(frame_bgr)
                self._popout.update_pixmap(self._last_pixmap)
        self._sync_overlays()

    def _on_popout_closed(self) -> None:
        self._popout = None
        self._sync_overlays()

    def close_popout(self) -> None:
        if self._popout is not None:
            self._popout.close()
            self._popout = None
