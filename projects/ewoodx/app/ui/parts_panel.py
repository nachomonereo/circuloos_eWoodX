"""
Native Assembly Parts / Squared Bounding-Box Blueprint + Cut List Widget.

Faithfully matches the classic Split Parts tab design (`parts_assembly_es.png`):
  - LEFT: Pure white architectural blueprint drawing with outer envelope dimension
    bars, individual OBB/AABB squared boxes, P01/P02 centered tags (green-filled
    when checked ready!), OBB | AABB toggle, and interactive part highlighting.
  - RIGHT: KPI summary header (ENVELOPE | PARTS | READY | Reset | CSV),
    clickable size-group filter chips (All N, 4x 720x80 mm, ...), and ultra-clean
    cut table with strikethrough on ready rows and amber angle pills.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from projects.ewoodx.app.i18n import tr
from projects.ewoodx.app.ui.theme import (
    BORDER,
    CUT_RED,
    INK,
    MUTED,
    OK_GREEN,
    WARN_AMBER,
    WHITE,
    make_swiss_icon,
)


class PartsBlueprintCanvas(QWidget):
    """Architectural blueprint showing every assembly polyline and its squared OBB/AABB box."""

    part_clicked = Signal(str)  # part_id

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.parts_data: dict[str, Any] = {}
        self.world_polylines: dict[str, list[list[float]]] = {}
        self.bbox_mode: str = "obb"  # "obb" | "aabb"
        self.active_group_key: str | None = None
        self.selected_part_id: str | None = None
        self._part_hit_rects: list[tuple[str, QPolygonF]] = []
        self.setMinimumSize(320, 260)

    def set_data(
        self,
        parts_data: dict[str, Any],
        world_polylines: list[dict[str, Any]],
        bbox_mode: str,
        active_group_key: str | None,
        selected_part_id: str | None,
    ) -> None:
        self.parts_data = parts_data or {}
        self.world_polylines = {str(pl.get("id")): (pl.get("points") or []) for pl in (world_polylines or [])}
        self.bbox_mode = bbox_mode
        self.active_group_key = active_group_key
        self.selected_part_id = selected_part_id
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(WHITE))

        # Subtle architectural grid
        p.setPen(QPen(QColor("#F3F0EA"), 1.0))
        step = 36
        for gx in range(0, self.width(), step):
            p.drawLine(gx, 0, gx, self.height())
        for gy in range(0, self.height(), step):
            p.drawLine(0, gy, self.width(), gy)

        items = self.parts_data.get("items") or []
        self._part_hit_rects = []
        if not items:
            p.setPen(QColor(MUTED))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No assembly polylines in active design")
            p.end()
            return

        # Compute overall design bounding box across all parts (+Y downward design coords)
        all_x: list[float] = []
        all_y: list[float] = []
        for it in items:
            pts = (
                it.get("obb_corners_design_mm")
                or it.get("aabb_corners_design_mm")
                or it.get("points_design_mm")
                or []
            )
            for pt in pts:
                all_x.append(float(pt[0]))
                all_y.append(float(pt[1]))
        if not all_x:
            p.end()
            return

        min_x, max_x = min(all_x), max(all_x)
        min_y, max_y = min(all_y), max(all_y)
        span_x = max(1.0, max_x - min_x)
        span_y = max(1.0, max_y - min_y)

        pad_l, pad_r, pad_t, pad_b = 64.0, 44.0, 86.0, 44.0
        avail_w = max(80.0, self.width() - pad_l - pad_r)
        avail_h = max(80.0, self.height() - pad_t - pad_b)
        scale = min(avail_w / span_x, avail_h / span_y)
        ox = pad_l + (avail_w - span_x * scale) * 0.5
        oy = pad_t + (avail_h - span_y * scale) * 0.5

        def to_px(dx_mm: float, dy_mm: float) -> QPointF:
            return QPointF(ox + (dx_mm - min_x) * scale, oy + (dy_mm - min_y) * scale)

        # Outer Master Envelope Dimension Callouts (top & left, exact match to parts_assembly_es.png!)
        env_tl = to_px(min_x, min_y)
        env_tr = to_px(max_x, min_y)
        env_bl = to_px(min_x, max_y)

        dim_font = QFont("Consolas", 9)
        dim_font.setBold(True)
        p.setFont(dim_font)
        p.setPen(QPen(QColor("#8C877E"), 1.0))

        # Top horizontal dimension line
        ty = env_tl.y() - 18.0
        p.drawLine(QPointF(env_tl.x(), ty), QPointF(env_tr.x(), ty))
        p.drawLine(QPointF(env_tl.x(), ty - 4), QPointF(env_tl.x(), ty + 4))
        p.drawLine(QPointF(env_tr.x(), ty - 4), QPointF(env_tr.x(), ty + 4))
        p.setPen(QColor(INK))
        p.drawText(
            QRectF(env_tl.x(), ty - 20, env_tr.x() - env_tl.x(), 16),
            Qt.AlignmentFlag.AlignCenter,
            f"{span_x:.0f} mm",
        )

        # Left vertical dimension line
        lx = env_tl.x() - 18.0
        p.setPen(QPen(QColor("#8C877E"), 1.0))
        p.drawLine(QPointF(lx, env_tl.y()), QPointF(lx, env_bl.y()))
        p.drawLine(QPointF(lx - 4, env_tl.y()), QPointF(lx + 4, env_tl.y()))
        p.drawLine(QPointF(lx - 4, env_bl.y()), QPointF(lx + 4, env_bl.y()))
        p.save()
        p.translate(lx - 12, (env_tl.y() + env_bl.y()) * 0.5)
        p.rotate(-90)
        p.setPen(QColor(INK))
        p.drawText(QRectF(-55, -10, 110, 20), Qt.AlignmentFlag.AlignCenter, f"{span_y:.0f} mm")
        p.restore()

        # Draw each part's squared box (OBB or AABB) + polyline contour + centered ID pill
        lbl_font = QFont("Consolas", 8)
        lbl_font.setBold(True)
        p.setFont(lbl_font)

        for it in items:
            pid = str(it.get("id", ""))
            gkey = str(it.get("group_key", ""))
            prepared = bool(it.get("prepared", False))
            is_sel = pid == self.selected_part_id
            is_grp = (self.active_group_key is not None) and (gkey == self.active_group_key)
            dimmed = (self.active_group_key is not None) and not is_grp and not is_sel

            corners = (
                it.get("aabb_corners_design_mm")
                if self.bbox_mode == "aabb"
                else (it.get("obb_corners_design_mm") or it.get("aabb_corners_design_mm"))
            ) or []
            if len(corners) < 3:
                continue

            qpoly = QPolygonF([to_px(c[0], c[1]) for c in corners])
            self._part_hit_rects.append((pid, qpoly))

            if is_sel or is_grp:
                fill = QColor(217, 130, 11, 52)
                stroke = QColor(INK if is_sel else WARN_AMBER)
                sw = 2.0
            elif prepared:
                fill = QColor(31, 122, 76, 36)
                stroke = QColor(CUT_RED)
                sw = 1.2
            elif dimmed:
                fill = QColor(248, 246, 241, 110)
                stroke = QColor("#D8D3C7")
                sw = 0.9
            else:
                fill = QColor(248, 245, 238, 175)
                stroke = QColor(CUT_RED)
                sw = 1.2

            p.setBrush(fill)
            p.setPen(QPen(stroke, sw))
            p.drawPolygon(qpoly)

            # Actual polyline curve inside box (in design coordinates)
            dpts = it.get("points_design_mm") or []
            if len(dpts) >= 2 and not dimmed:
                p.setPen(QPen(QColor(INK if is_sel else CUT_RED), 1.4 if is_sel else 1.0))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPolyline(QPolygonF([to_px(pt[0], pt[1]) for pt in dpts]))

            # Centered crisp ID pill (solid forest green when prepared, crisp white when pending!)
            center = it.get("center_design_mm")
            if center and len(center) >= 2:
                cp = to_px(center[0], center[1])
            else:
                cp = qpoly.boundingRect().center()
            if not dimmed or is_sel or is_grp:
                pw = max(28, len(pid) * 7 + 10)
                pr = QRectF(cp.x() - pw * 0.5, cp.y() - 9, pw, 18)
                if prepared:
                    p.fillRect(pr, QColor(OK_GREEN))
                    p.setPen(QColor(WHITE))
                elif is_sel:
                    p.fillRect(pr, QColor(INK))
                    p.setPen(QColor(WHITE))
                else:
                    p.fillRect(pr, QColor(WHITE))
                    p.setPen(QPen(QColor("#CFCAC0"), 1.0))
                    p.drawRect(pr)
                    p.setPen(QColor(INK))
                p.drawText(pr, Qt.AlignmentFlag.AlignCenter, pid)

        p.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pt = event.position()
        for pid, qpoly in reversed(self._part_hit_rects):
            if qpoly.containsPoint(pt, Qt.FillRule.OddEvenFill):
                self.part_clicked.emit(pid)
                return


class PartsListWidget(QWidget):
    """Split Assembly Blueprint (left) + Squared Bounding-Box Cut List (right)."""

    part_toggled = Signal(str, bool)
    part_selected = Signal(str)
    export_csv_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.lang = "en"
        self._updating = False
        self._snapshot: dict[str, Any] = {}
        self._items: list[dict[str, Any]] = []
        self._filtered_items: list[dict[str, Any]] = []
        self._bbox_mode: str = "obb"
        self._active_group_key: str | None = None
        self._selected_part_id: str | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(1)

        # ---- LEFT PANE: Blueprint Canvas + Floating Pills ----
        self.left_pane = QWidget()
        self.left_pane.setObjectName("PartsLeftPane")
        self.left_pane.setStyleSheet("QWidget#PartsLeftPane { background-color: #FFFFFF; }")
        llay = QVBoxLayout(self.left_pane)
        llay.setContentsMargins(0, 0, 0, 0)
        self.blueprint = PartsBlueprintCanvas(self.left_pane)
        self.blueprint.part_clicked.connect(self._on_blueprint_part_clicked)
        llay.addWidget(self.blueprint)

        # Floating top-left badge
        self.bp_badge = QFrame(self.left_pane)
        self.bp_badge.setObjectName("FloatingPill")
        bplay = QHBoxLayout(self.bp_badge)
        bplay.setContentsMargins(10, 5, 10, 5)
        self.bp_badge_lbl = QLabel("ASSEMBLY · BBOX (OBB)")
        self.bp_badge_lbl.setStyleSheet(
            "font-family: 'Consolas', monospace; font-size: 11px; font-weight: 700; letter-spacing: 0.6px; border: none;"
        )
        bplay.addWidget(self.bp_badge_lbl)

        # Floating top-right OBB | AABB toggle
        self.mode_toggle = QFrame(self.left_pane)
        self.mode_toggle.setObjectName("FloatingPill")
        mtlay = QHBoxLayout(self.mode_toggle)
        mtlay.setContentsMargins(0, 0, 0, 0)
        mtlay.setSpacing(0)
        self.btn_obb = QPushButton("OBB")
        self.btn_obb.setProperty("role", "lang")
        self.btn_obb.setProperty("active", True)
        self.btn_obb.clicked.connect(lambda: self._set_bbox_mode("obb"))
        self.btn_aabb = QPushButton("AABB")
        self.btn_aabb.setProperty("role", "lang")
        self.btn_aabb.setProperty("active", False)
        self.btn_aabb.clicked.connect(lambda: self._set_bbox_mode("aabb"))
        mtlay.addWidget(self.btn_obb)
        mtlay.addWidget(self.btn_aabb)

        # ---- RIGHT PANE: KPI Strip + Filter Chips + Cut Table ----
        self.right_pane = QWidget()
        self.right_pane.setObjectName("PartsRightPane")
        self.right_pane.setStyleSheet("QWidget#PartsRightPane { background-color: #FFFFFF; }")
        rlay = QVBoxLayout(self.right_pane)
        rlay.setContentsMargins(0, 0, 0, 0)
        rlay.setSpacing(0)

        # Top KPI cream header (ENVELOPE | PARTS | READY | Reset | CSV)
        kpi_bar = QFrame()
        kpi_bar.setObjectName("PartsKpiBar")
        kpi_bar.setStyleSheet("QFrame#PartsKpiBar { background-color: #FAF8F3; border-bottom: 1px solid #DFDBD2; }")
        klay = QHBoxLayout(kpi_bar)
        klay.setContentsMargins(16, 10, 16, 10)
        klay.setSpacing(24)

        self.kpi_env_title = QLabel("ENVELOPE")
        self.kpi_env_val = QLabel("0 × 0 mm")
        self.kpi_cnt_title = QLabel("PARTS")
        self.kpi_cnt_val = QLabel("0")
        self.kpi_rdy_title = QLabel("READY")
        self.kpi_rdy_val = QLabel("0 / 0")

        for t_lbl, v_lbl in (
            (self.kpi_env_title, self.kpi_env_val),
            (self.kpi_cnt_title, self.kpi_cnt_val),
            (self.kpi_rdy_title, self.kpi_rdy_val),
        ):
            t_lbl.setStyleSheet("color: #7A766E; font-size: 10px; font-weight: 700; letter-spacing: 0.6px; border: none; background: transparent;")
            v_lbl.setStyleSheet("color: #111111; font-family: 'Consolas', monospace; font-size: 14px; font-weight: 700; border: none; background: transparent;")
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(t_lbl)
            col.addWidget(v_lbl)
            klay.addLayout(col)

        klay.addStretch()

        self.reset_btn = QPushButton()
        self.reset_btn.setIcon(make_swiss_icon("undo"))
        self.reset_btn.setProperty("role", "header_icon")
        self.reset_btn.clicked.connect(self._reset_all_checks)

        self.export_btn = QPushButton("CSV")
        self.export_btn.setProperty("role", "primary")
        self.export_btn.clicked.connect(self.export_csv_requested.emit)

        klay.addWidget(self.reset_btn)
        klay.addWidget(self.export_btn)
        rlay.addWidget(kpi_bar)

        # Clickable Group Filter Chips row
        self.chips_bar = QFrame()
        self.chips_bar.setObjectName("PartsChipsBar")
        self.chips_bar.setStyleSheet("QFrame#PartsChipsBar { background-color: #FFFFFF; border-bottom: 1px solid #EFECE6; }")
        self.chips_layout = QHBoxLayout(self.chips_bar)
        self.chips_layout.setContentsMargins(16, 10, 16, 10)
        self.chips_layout.setSpacing(6)
        rlay.addWidget(self.chips_bar)

        # Clean 5-column Cut Table (exact match to parts_assembly_es.png!)
        self.table = QTableWidget(0, 5)
        self.table.setAlternatingRowColors(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setShowGrid(False)
        self.table.setStyleSheet(
            "QTableWidget { background: #FFFFFF; border: none; }"
            "QTableWidget::item { border-bottom: 1px solid #EFECE6; padding: 4px 8px; }"
            "QTableWidget::item:selected { background-color: #F6F3EC; color: #111111; }"
        )
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 38)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.cellClicked.connect(self._on_cell_clicked)
        rlay.addWidget(self.table, stretch=1)

        self.splitter.addWidget(self.left_pane)
        self.splitter.addWidget(self.right_pane)
        self.splitter.setSizes([640, 720])
        root.addWidget(self.splitter, stretch=1)

        self.retranslate("en")

    def _layout_floating(self) -> None:
        self.bp_badge.adjustSize()
        self.bp_badge.move(14, 12)
        self.mode_toggle.adjustSize()
        self.mode_toggle.move(max(14, self.left_pane.width() - self.mode_toggle.width() - 14), 12)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_floating()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._layout_floating()

    def retranslate(self, lang: str) -> None:
        self.lang = lang
        self.kpi_env_title.setText(tr(lang, "parts_envelope"))
        self.kpi_cnt_title.setText(tr(lang, "parts_count_lbl"))
        self.kpi_rdy_title.setText(tr(lang, "parts_ready_lbl"))
        self.export_btn.setText(tr(lang, "parts_export_csv"))
        self.reset_btn.setToolTip(tr(lang, "parts_reset_tip"))
        self.table.setHorizontalHeaderLabels(
            [
                tr(lang, "parts_col_ready"),
                tr(lang, "parts_col_id"),
                tr(lang, "parts_col_box"),
                tr(lang, "parts_col_angle_aabb"),
                tr(lang, "parts_col_layer"),
            ]
        )
        if self._snapshot:
            self._rebuild_view()

    def _set_bbox_mode(self, mode: str) -> None:
        self._bbox_mode = mode
        for b, active in ((self.btn_obb, mode == "obb"), (self.btn_aabb, mode == "aabb")):
            b.setProperty("active", active)
            b.style().unpolish(b)
            b.style().polish(b)
        self._rebuild_view()

    def _set_group_filter(self, gkey: str | None) -> None:
        self._active_group_key = None if self._active_group_key == gkey else gkey
        self._rebuild_view()

    def _reset_all_checks(self) -> None:
        for it in self._items:
            if it.get("prepared"):
                self.part_toggled.emit(str(it["id"]), False)

    def set_snapshot(self, snapshot: dict[str, Any]) -> None:
        self._snapshot = snapshot or {}
        self._rebuild_view()

    def _rebuild_view(self) -> None:
        mosaic = self._snapshot.get("mosaic") or {}
        parts = mosaic.get("parts") or {}
        items = parts.get("items") or []
        groups = parts.get("groups") or []
        master = parts.get("master_bbox") or {"width_mm": 0.0, "height_mm": 0.0}
        self._items = items

        mw = float(master.get("width_mm", 0.0))
        mh = float(master.get("height_mm", 0.0))
        total = int(parts.get("total_count", len(items)))
        ready = int(parts.get("prepared_count", 0))

        badge_key = "parts_badge_aabb" if self._bbox_mode == "aabb" else "parts_badge_obb"
        self.bp_badge_lbl.setText(tr(self.lang, badge_key, w=mw, h=mh))
        self.kpi_env_val.setText(f"{mw:.0f} × {mh:.0f} mm")
        self.kpi_cnt_val.setText(str(total))
        self.kpi_rdy_val.setText(f"{ready} / {total}")

        # Rebuild clickable filter chips
        while self.chips_layout.count():
            ch = self.chips_layout.takeAt(0)
            if ch.widget():
                ch.widget().deleteLater()

        btn_all = QPushButton(tr(self.lang, "parts_all", n=total))
        btn_all.setProperty("role", "chip")
        btn_all.setProperty("active", self._active_group_key is None)
        btn_all.clicked.connect(lambda: self._set_group_filter(None))
        self.chips_layout.addWidget(btn_all)

        for g in groups[:7]:
            gkey = str(g["key"])
            chip = QPushButton(f"{g['count']}×  {g['length_mm']:.0f} × {g['width_mm']:.0f} mm")
            chip.setProperty("role", "chip")
            chip.setProperty("active", self._active_group_key == gkey)
            chip.clicked.connect(lambda _=False, k=gkey: self._set_group_filter(k))
            self.chips_layout.addWidget(chip)
        self.chips_layout.addStretch()

        # Filter table rows
        if self._active_group_key is not None:
            filtered = [it for it in items if str(it.get("group_key", "")) == self._active_group_key]
        else:
            filtered = list(items)
        self._filtered_items = filtered

        self._updating = True
        self.table.setRowCount(len(filtered))
        for row, it in enumerate(filtered):
            prepared = bool(it.get("prepared", False))

            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk.setCheckState(Qt.CheckState.Checked if prepared else Qt.CheckState.Unchecked)
            chk.setData(Qt.ItemDataRole.UserRole, it["id"])
            self.table.setItem(row, 0, chk)

            id_item = QTableWidgetItem(str(it["id"]))
            id_f = QFont("Consolas", 10)
            id_f.setBold(True)
            id_item.setFont(id_f)
            self.table.setItem(row, 1, id_item)

            if self._bbox_mode == "aabb":
                box_txt = f"{it['aabb_w_mm']:.0f} × {it['aabb_h_mm']:.0f} mm"
            else:
                box_txt = f"{it['length_mm']:.0f} × {it['width_mm']:.0f} mm"
            box_item = QTableWidgetItem(box_txt)
            bf = QFont("Consolas", 10)
            bf.setBold(not prepared)
            bf.setStrikeOut(prepared)
            box_item.setFont(bf)
            if prepared:
                box_item.setForeground(QColor(MUTED))
            self.table.setItem(row, 2, box_item)

            ang = float(it.get("angle_deg", 0.0))
            is_orth = bool(it.get("is_orthogonal", True))
            if is_orth:
                ang_item = QTableWidgetItem(f"{ang:.0f}°")
                ang_item.setForeground(QColor(MUTED))
            else:
                ang_item = QTableWidgetItem(f"[{ang:.1f}°]  AABB {it['aabb_w_mm']:.0f}×{it['aabb_h_mm']:.0f}")
                ang_item.setForeground(QColor(WARN_AMBER))
                af = QFont("Consolas", 9)
                af.setBold(True)
                ang_item.setFont(af)
            self.table.setItem(row, 3, ang_item)

            lyr_item = QTableWidgetItem(str(it.get("layer", "")).upper())
            lyr_item.setForeground(QColor(MUTED))
            self.table.setItem(row, 4, lyr_item)

        self._updating = False

        w_polylines = (mosaic.get("world_design") or {}).get("polylines") or []
        self.blueprint.set_data(
            parts_data=parts,
            world_polylines=w_polylines,
            bbox_mode=self._bbox_mode,
            active_group_key=self._active_group_key,
            selected_part_id=self._selected_part_id,
        )
        self._layout_floating()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating or item.column() != 0:
            return
        part_id = item.data(Qt.ItemDataRole.UserRole)
        if part_id:
            self.part_toggled.emit(str(part_id), item.checkState() == Qt.CheckState.Checked)

    def _on_cell_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._filtered_items):
            it = self._filtered_items[row]
            self._selected_part_id = str(it.get("id", ""))
            self._rebuild_view()
            eid = it.get("elem_id")
            if eid:
                self.part_selected.emit(str(eid))

    def _on_blueprint_part_clicked(self, part_id: str) -> None:
        self._selected_part_id = None if self._selected_part_id == part_id else part_id
        self._rebuild_view()
        for row, it in enumerate(self._filtered_items):
            if str(it.get("id")) == part_id:
                self.table.selectRow(row)
                break
