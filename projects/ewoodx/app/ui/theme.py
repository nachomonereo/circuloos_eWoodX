"""
Minimalism & Swiss Style Theme and Crisp Vector Icons for WX — eWoodX.

Faithfully matches the clean Swiss workshop aesthetic:
  - Ink / Primary:      #111111
  - Surface / Canvas:   #FFFFFF
  - Subtle Grid / Warm: #F5F1E8 / #FAF8F3
  - Muted / Secondary:  #7A766E
  - Timber Accent:      #B38B6D
  - Amber Joint Cut:    #D9820B
  - Alert / Cut Red:    #C9332B
  - Mill Steel Blue:    #1B6B8A
  - Precision Green:    #1F7A4C
  - Hairline Border:    #DFDBD2
  - Sharp geometry:     0–2 px radius, zero emojis.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap


INK = "#111111"
WHITE = "#FFFFFF"
CANVAS_BG = "#F5F1E8"
MUTED = "#7A766E"
TIMBER = "#B38B6D"
BORDER = "#DFDBD2"
CUT_RED = "#C9332B"
MILL_TEAL = "#1B6B8A"
OK_GREEN = "#1F7A4C"
WARN_AMBER = "#D9820B"


SWISS_QSS = f"""
QMainWindow, QDialog {{
    background-color: {WHITE};
    color: {INK};
    font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif;
    font-size: 13px;
}}

QWidget {{
    color: {INK};
}}

QFrame#TopBar {{
    background-color: {WHITE};
    border-bottom: 1px solid {BORDER};
}}

QFrame#MicroBar {{
    background-color: {WHITE};
    border-top: 1px solid {BORDER};
    border-bottom: 1px solid #EFECE6;
}}

QFrame#BottomDock {{
    background-color: {WHITE};
}}

QFrame#WarningBanner {{
    background-color: #FFF5F5;
    border-bottom: 1px solid #F3C4C0;
}}

QFrame#WarningBanner[severity="warn"] {{
    background-color: #FFFBEB;
    border-bottom: 1px solid #F2DCA0;
}}

QFrame#WarningBanner[severity="ok"] {{
    background-color: {WHITE};
    border-bottom: 1px solid {BORDER};
}}

QFrame#FloatingPill {{
    background-color: rgba(255, 255, 255, 245);
    border: 1px solid {BORDER};
    border-radius: 2px;
}}

QFrame#FloatingPillDark {{
    background-color: rgba(24, 24, 24, 232);
    border: 1px solid #2E2E2E;
    border-radius: 2px;
}}

QFrame#FloatingElemBar {{
    background-color: {WHITE};
    border: 1px solid {INK};
    border-radius: 2px;
}}

QSplitter::handle {{
    background-color: {BORDER};
    width: 1px;
    height: 1px;
}}

QPushButton {{
    background-color: {WHITE};
    color: {INK};
    border: 1px solid {BORDER};
    border-radius: 2px;
    padding: 5px 10px;
    font-weight: 600;
    font-size: 12px;
}}

QPushButton:hover {{
    background-color: #F6F3EC;
    border-color: {INK};
}}

QPushButton:pressed {{
    background-color: #ECE7DC;
}}

QPushButton:disabled {{
    color: #B4AFA6;
    border-color: #EAE6DD;
    background-color: #FCFBFA;
}}

/* Giant Workshop Dock Buttons (matching classic Swiss Split design) */
QPushButton[role="dock"] {{
    background-color: {WHITE};
    color: {INK};
    border: 1px solid {INK};
    border-radius: 2px;
    padding: 8px 14px;
    font-size: 13px;
    font-weight: 600;
    min-height: 48px;
}}

QPushButton[role="dock"]:hover {{
    background-color: #F6F3EC;
}}

QPushButton[role="dock"]:disabled {{
    color: #B4AFA6;
    border-color: #DFDBD2;
    background-color: #FAF9F6;
}}

QPushButton[role="dock_send"] {{
    background-color: {INK};
    color: {WHITE};
    border: 1px solid {INK};
    border-radius: 2px;
    padding: 8px 18px;
    font-size: 13px;
    font-weight: 700;
    min-height: 48px;
}}

QPushButton[role="dock_send"]:hover {{
    background-color: #292929;
}}

QPushButton[role="dock_send_live"] {{
    background-color: {CUT_RED};
    color: {WHITE};
    border: 1px solid {CUT_RED};
    border-radius: 2px;
    padding: 8px 18px;
    font-size: 13px;
    font-weight: 700;
    min-height: 48px;
}}

QPushButton[role="dock_send_live"]:hover {{
    background-color: #A8251E;
}}

QPushButton[role="dock_square"] {{
    background-color: {WHITE};
    color: {INK};
    border: 1px solid {INK};
    border-radius: 2px;
    padding: 0px;
    min-height: 48px;
    min-width: 44px;
}}

QPushButton[role="dock_square"]:hover {{
    background-color: #F6F3EC;
}}

QPushButton[role="dock_blank"] {{
    background-color: {WHITE};
    color: {CUT_RED};
    border: 1px solid {BORDER};
    border-radius: 2px;
    padding: 0px;
    min-height: 48px;
    min-width: 44px;
}}

QPushButton[role="dock_blank"]:hover {{
    background-color: #FFF5F5;
    border-color: {CUT_RED};
}}

QPushButton[role="primary"] {{
    background-color: {INK};
    color: {WHITE};
    border: 1px solid {INK};
    padding: 6px 14px;
}}

QPushButton[role="primary"]:hover {{
    background-color: #2B2B2B;
}}

QPushButton[role="accent"] {{
    background-color: {TIMBER};
    color: {WHITE};
    border: 1px solid {TIMBER};
    padding: 6px 14px;
}}

QPushButton[role="danger"] {{
    background-color: {CUT_RED};
    color: {WHITE};
    border: 1px solid {CUT_RED};
    padding: 6px 14px;
}}

QPushButton[role="danger"]:hover {{
    background-color: #A8251E;
}}

/* Floating Canvas Micro-Tools */
QPushButton[role="tool"] {{
    background-color: {WHITE};
    color: {INK};
    border: 1px solid {BORDER};
    border-radius: 2px;
    padding: 0px;
    min-width: 30px;
    max-width: 30px;
    min-height: 30px;
    max-height: 30px;
}}

QPushButton[role="tool"]:hover {{
    border-color: {INK};
    background-color: #F6F3EC;
}}

QPushButton[role="tool"][active="true"] {{
    background-color: {INK};
    color: {WHITE};
    border-color: {INK};
}}

QPushButton[role="tool_dark"] {{
    background-color: #181818;
    color: #E0E0E0;
    border: 1px solid #333333;
    border-radius: 2px;
    padding: 4px 9px;
    font-size: 11px;
    font-weight: 600;
}}

QPushButton[role="tool_dark"]:hover {{
    border-color: #888888;
    color: {WHITE};
}}

QPushButton[role="tool_dark"][active="true"] {{
    background-color: {WHITE};
    color: {INK};
    border-color: {WHITE};
}}

/* Top Center Tabs */
QPushButton[role="tab"] {{
    background-color: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    padding: 12px 12px 10px 12px;
    color: {MUTED};
    font-weight: 500;
    font-size: 13px;
}}

QPushButton[role="tab"]:hover {{
    color: {INK};
    background-color: transparent;
}}

QPushButton[role="tab"][active="true"] {{
    color: {INK};
    font-weight: 700;
    border-bottom: 2px solid {INK};
}}

/* Segmented EN | ES | NL */
QPushButton[role="lang"] {{
    background-color: {WHITE};
    border: 1px solid {BORDER};
    border-radius: 0px;
    padding: 4px 8px;
    font-size: 11px;
    font-weight: 700;
    color: {MUTED};
}}

QPushButton[role="lang"]:hover {{
    color: {INK};
}}

QPushButton[role="lang"][active="true"] {{
    background-color: {INK};
    border: 1px solid {INK};
    color: {WHITE};
}}

/* Top Right Icon Squares (Menu & Close) */
QPushButton[role="header_icon"] {{
    background-color: {WHITE};
    border: 1px solid {BORDER};
    border-radius: 2px;
    padding: 0px;
    min-width: 32px;
    max-width: 32px;
    min-height: 30px;
    max-height: 30px;
}}

QPushButton[role="header_icon"]:hover {{
    border-color: {INK};
    background-color: #F6F3EC;
}}

QPushButton[role="close"] {{
    background-color: {WHITE};
    border: 1px solid {BORDER};
    border-radius: 2px;
    padding: 0px;
    min-width: 32px;
    max-width: 32px;
    min-height: 30px;
    max-height: 30px;
    font-size: 15px;
    font-weight: 600;
    color: {INK};
}}

QPushButton[role="close"]:hover {{
    background-color: {CUT_RED};
    border-color: {CUT_RED};
    color: {WHITE};
}}

/* Filter Chips (Parts tab) */
QPushButton[role="chip"] {{
    background-color: {WHITE};
    color: {INK};
    border: 1px solid {BORDER};
    border-radius: 2px;
    padding: 4px 9px;
    font-size: 11px;
    font-weight: 600;
}}

QPushButton[role="chip"]:hover {{
    border-color: {INK};
}}

QPushButton[role="chip"][active="true"] {{
    background-color: {INK};
    color: {WHITE};
    border-color: {INK};
}}

/* Subtle Sample Links in bottom caption */
QPushButton[role="micro_link"] {{
    background-color: transparent;
    border: none;
    padding: 0px 3px;
    color: {MUTED};
    font-size: 11px;
    font-weight: 600;
    text-decoration: underline;
}}

QPushButton[role="micro_link"]:hover {{
    color: {INK};
}}

QPushButton[role="master"] {{
    background-color: #1A1A1A;
    color: {WHITE};
    border: 1px solid #1A1A1A;
    padding: 10px 14px;
    text-align: left;
    font-size: 13px;
}}

QPushButton[role="master"]:hover {{
    background-color: #333333;
}}

QPushButton#ModePillBtn {{
    padding: 2px 7px;
    border-radius: 2px;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.6px;
}}

QPushButton#ModePillBtn[mode="live"] {{
    background-color: #E7F6EE;
    color: {OK_GREEN};
    border: 1px solid #A7DEC0;
}}

QPushButton#ModePillBtn[mode="simulation"] {{
    background-color: #FEF3C7;
    color: #92400E;
    border: 1px solid #F5D06B;
}}

QGroupBox {{
    background-color: {WHITE};
    border: 1px solid {BORDER};
    border-radius: 2px;
    margin-top: 12px;
    padding: 14px 10px 10px 10px;
    font-weight: 700;
    font-size: 12px;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
    background-color: {CANVAS_BG};
    color: {INK};
}}

QScrollArea {{
    background-color: {CANVAS_BG};
    border: none;
}}

QScrollArea > QWidget > QWidget {{
    background-color: {CANVAS_BG};
}}

QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border: 1px solid {INK};
    border-radius: 1px;
    background-color: {WHITE};
}}

QCheckBox::indicator:checked {{
    background-color: {OK_GREEN};
    border: 1px solid {OK_GREEN};
}}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background-color: {WHITE};
    border: 1px solid {BORDER};
    border-radius: 2px;
    padding: 4px 8px;
    min-height: 22px;
}}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border-color: {INK};
}}

QTabWidget::pane {{
    border: 1px solid {BORDER};
    background-color: {CANVAS_BG};
}}

QTabBar::tab {{
    background-color: {WHITE};
    color: {MUTED};
    border: 1px solid {BORDER};
    border-bottom: none;
    padding: 8px 16px;
    font-weight: 600;
}}

QTabBar::tab:selected {{
    color: {INK};
    background-color: {CANVAS_BG};
    border-bottom: 2px solid {INK};
}}

QTableWidget {{
    background-color: {WHITE};
    gridline-color: #EFECE6;
    border: none;
    selection-background-color: #F6F3EC;
    selection-color: {INK};
    font-family: "Consolas", "Cascadia Mono", "Segoe UI", monospace;
    font-size: 12px;
}}

QHeaderView::section {{
    background-color: {WHITE};
    color: {MUTED};
    border: none;
    border-top: 1px solid #EFECE6;
    border-bottom: 1px solid {BORDER};
    padding: 8px 8px;
    font-family: "Segoe UI", Arial, sans-serif;
    font-weight: 700;
    font-size: 10px;
    letter-spacing: 0.5px;
}}

QPlainTextEdit {{
    background-color: #141414;
    color: #EAEAEA;
    border: 1px solid {INK};
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 11px;
}}
"""


def make_swiss_icon(kind: str, color: str = INK, size: int = 18) -> QIcon:
    """Draw sharp minimalist 1-bit Swiss icons programmatically (no emojis/external files)."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.SquareCap, Qt.PenJoinStyle.MiterJoin)
    p.setPen(pen)

    m = 3.2
    w = size - 2 * m
    cx = size * 0.5
    cy = size * 0.5

    if kind == "new":
        p.drawLine(QPointF(cx, m), QPointF(cx, size - m))
        p.drawLine(QPointF(m, cy), QPointF(size - m, cy))
    elif kind == "scan":
        # Viewfinder corners + center dot (matching classic Scan button!)
        c = 3.5
        p.drawLine(QPointF(m, m), QPointF(m + c, m))
        p.drawLine(QPointF(m, m), QPointF(m, m + c))
        p.drawLine(QPointF(size - m, m), QPointF(size - m - c, m))
        p.drawLine(QPointF(size - m, m), QPointF(size - m, m + c))
        p.drawLine(QPointF(m, size - m), QPointF(m + c, size - m))
        p.drawLine(QPointF(m, size - m), QPointF(m, size - m - c))
        p.drawLine(QPointF(size - m, size - m), QPointF(size - m - c, size - m))
        p.drawLine(QPointF(size - m, size - m), QPointF(size - m, size - m - c))
        p.drawRect(QRectF(cx - 2.0, cy - 2.0, 4.0, 4.0))
    elif kind == "upload":
        p.drawLine(QPointF(cx, size - m - 2), QPointF(cx, m + 1))
        p.drawLine(QPointF(cx - 4, m + 5), QPointF(cx, m + 1))
        p.drawLine(QPointF(cx + 4, m + 5), QPointF(cx, m + 1))
        p.drawLine(QPointF(m, size - m), QPointF(size - m, size - m))
    elif kind == "rescan":
        p.drawArc(QRectF(m, m, w, w), 35 * 16, 290 * 16)
        p.drawLine(QPointF(size - m - 1, m + 1), QPointF(size - m - 1, m + 5))
        p.drawLine(QPointF(size - m - 1, m + 1), QPointF(size - m - 5, m + 1))
    elif kind == "send":
        # Crisp hollow triangle play/send icon (exact match to classic Send button!)
        p.drawLine(QPointF(m + 2, m + 1), QPointF(size - m - 1, cy))
        p.drawLine(QPointF(size - m - 1, cy), QPointF(m + 2, size - m - 1))
        p.drawLine(QPointF(m + 2, size - m - 1), QPointF(m + 2, m + 1))
    elif kind == "blank":
        # Circle with diagonal slash (exact match to classic Blank button!)
        p.drawEllipse(QRectF(m, m, w, w))
        p.drawLine(QPointF(m + 2.2, m + 2.2), QPointF(size - m - 2.2, size - m - 2.2))
    elif kind == "project":
        p.drawRect(QRectF(m, m + 2, w, w - 4))
        p.drawEllipse(QPointF(cx, cy), 2.5, 2.5)
    elif kind == "next":
        p.drawLine(QPointF(cx - 2, m + 2), QPointF(cx + 3, cy))
        p.drawLine(QPointF(cx + 3, cy), QPointF(cx - 2, size - m - 2))
    elif kind == "back":
        p.drawLine(QPointF(cx + 2, m + 2), QPointF(cx - 3, cy))
        p.drawLine(QPointF(cx - 3, cy), QPointF(cx + 2, size - m - 2))
    elif kind == "settings":
        for dy in (-4.0, 0.0, 4.0):
            p.drawLine(QPointF(m, cy + dy), QPointF(size - m, cy + dy))
    elif kind == "lock":
        p.drawRect(QRectF(m + 2, cy - 1, w - 4, w * 0.52))
        p.drawArc(QRectF(m + 4, m, w - 8, w * 0.6), 0, 180 * 16)
    elif kind == "center":
        p.drawEllipse(QPointF(cx, cy), 3.0, 3.0)
        p.drawLine(QPointF(cx, m - 0.5), QPointF(cx, cy - 3.0))
        p.drawLine(QPointF(cx, cy + 3.0), QPointF(cx, size - m + 0.5))
        p.drawLine(QPointF(m - 0.5, cy), QPointF(cx - 3.0, cy))
        p.drawLine(QPointF(cx + 3.0, cy), QPointF(size - m + 0.5, cy))
    elif kind == "rotate":
        p.drawArc(QRectF(m + 0.5, m + 0.5, w - 1, w - 1), -30 * 16, 280 * 16)
        p.drawLine(QPointF(size - m - 1, m + 1.5), QPointF(size - m - 1, m + 5.5))
        p.drawLine(QPointF(size - m - 1, m + 1.5), QPointF(size - m - 5, m + 1.5))
    elif kind == "nest":
        p.drawRect(QRectF(m, m, w * 0.55, w * 0.55))
        p.drawRect(QRectF(m + w * 0.45, m + w * 0.45, w * 0.55, w * 0.55))
    elif kind == "trash":
        p.drawLine(QPointF(m, m + 2), QPointF(size - m, m + 2))
        p.drawRect(QRectF(m + 2, m + 2, w - 4, w - 2))
    elif kind == "undo":
        p.drawArc(QRectF(m + 1, m + 2, w - 2, w - 2), 0, 210 * 16)
        p.drawLine(QPointF(m + 1, m + 5), QPointF(m + 1, m + 1))
        p.drawLine(QPointF(m + 1, m + 5), QPointF(m + 5, m + 5))
    elif kind == "snap":
        p.drawArc(QRectF(m + 1.5, m + 1.0, w - 3.0, w - 3.0), 0, 180 * 16)
        p.drawLine(QPointF(m + 1.5, cy), QPointF(m + 1.5, size - m))
        p.drawLine(QPointF(size - m - 1.5, cy), QPointF(size - m - 1.5, size - m))
        p.drawLine(QPointF(m + 0.5, size - m - 3.0), QPointF(m + 3.0, size - m - 3.0))
        p.drawLine(QPointF(size - m - 3.0, size - m - 3.0), QPointF(size - m - 0.5, size - m - 3.0))

    p.end()
    return QIcon(pm)
