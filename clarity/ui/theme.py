"""Colors, fonts and the style sheet. Light, dark (true black) and follow-the-system."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QColor, QFontDatabase, QGuiApplication, QPalette

FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"

# The Deckhand palette. Coral is kept for alerts.
NAVY = "#14213D"
TEAL = "#1F7A74"
TURQUOISE = "#3CC3B6"
SAND = "#E9D8A6"
CREAM = "#FBF7EE"
CORAL = "#E4664B"

LIGHT = dict(
    bg=CREAM, surface="#FFFFFF", sunken="#F3EEE2", text=NAVY, muted="#5D6577", faint="#8B91A0",
    border="#E3DCCB", accent=TEAL, accent_text="#FFFFFF", accent_soft="#DCEFEC", select="#CFEAE6",
    alert=CORAL, alert_soft="#FBE3DC", ok="#2E8B57", warn="#B7791F", nav_active="#EFE7D3",
)
DARK = dict(
    bg="#000000", surface="#0E0E10", sunken="#161618", text="#FFFFFF", muted="#A3A3AB", faint="#74747C",
    border="#26262A", accent=TURQUOISE, accent_text="#00110F", accent_soft="#0D2A28", select="#123B37",
    alert="#FF7A5C", alert_soft="#3A1710", ok="#4ADE80", warn="#F2B84B", nav_active="#1A1A1D",
)

SANS = "DM Sans"
SERIF = "DM Serif Display"


def load_fonts() -> None:
    for f in sorted(FONTS.glob("*.woff*")) + sorted(FONTS.glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))
    # The bundled fonts cover Latin only; names in other scripts fall back to the system's fonts.
    fallbacks = ["Segoe UI", "Yu Gothic UI", "Microsoft YaHei UI", "Malgun Gothic", "Nirmala UI",
                 "Segoe UI Symbol", "Segoe UI Emoji", "Noto Sans", "Noto Sans CJK JP"]
    for fam in (SANS, SERIF):
        QFont.insertSubstitutions(fam, fallbacks)


def system_is_dark() -> bool:
    hints = QGuiApplication.styleHints()
    try:
        return hints.colorScheme() == Qt.ColorScheme.Dark
    except AttributeError:
        return QGuiApplication.palette().color(QPalette.Window).lightness() < 128


def colors(mode: str) -> dict:
    dark = system_is_dark() if mode == "system" else mode == "dark"
    c = dict(DARK if dark else LIGHT)
    c["dark"] = dark
    return c


def palette(c: dict) -> QPalette:
    p = QPalette()
    p.setColor(QPalette.Window, QColor(c["bg"]))
    p.setColor(QPalette.WindowText, QColor(c["text"]))
    p.setColor(QPalette.Base, QColor(c["surface"]))
    p.setColor(QPalette.AlternateBase, QColor(c["sunken"]))
    p.setColor(QPalette.Text, QColor(c["text"]))
    p.setColor(QPalette.Button, QColor(c["surface"]))
    p.setColor(QPalette.ButtonText, QColor(c["text"]))
    p.setColor(QPalette.Highlight, QColor(c["select"]))
    p.setColor(QPalette.HighlightedText, QColor(c["text"]))
    p.setColor(QPalette.PlaceholderText, QColor(c["faint"]))
    p.setColor(QPalette.ToolTipBase, QColor(c["surface"]))
    p.setColor(QPalette.ToolTipText, QColor(c["text"]))
    p.setColor(QPalette.Link, QColor(c["accent"]))
    return p


def _check_icon(color: str) -> str:
    """A small check mark drawn in the given color, saved once (style sheets need a file path)."""
    from ..core.db import data_dir
    d = data_dir() / "ui"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"check-{color.strip('#')}.svg"
    if not p.exists():
        p.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M3.5 8.4l3 3 6-6.4" '
                     f'fill="none" stroke="{color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
                     encoding="utf-8")
    return p.as_posix()


def stylesheet(c: dict) -> str:
    check = _check_icon(c["accent_text"])
    return f"""
* {{ font-family: "{SANS}"; font-size: 14px; color: {c['text']}; }}
QMainWindow, QWidget#Page, QWidget#Start, QStackedWidget {{ background: {c['bg']}; }}
QLabel {{ background: transparent; }}
QLabel[role="display"] {{ font-family: "{SERIF}"; font-size: 40px; }}
QLabel[role="title"] {{ font-family: "{SERIF}"; font-size: 28px; }}
QLabel[role="heading"] {{ font-size: 16px; font-weight: 600; }}
QLabel[role="muted"] {{ color: {c['muted']}; }}
QLabel[role="faint"] {{ color: {c['faint']}; font-size: 13px; }}
QLabel[role="stat"] {{ font-family: "{SERIF}"; font-size: 30px; }}
QLabel[role="statlabel"] {{ color: {c['muted']}; font-size: 13px; }}
QLabel[role="alert"] {{ color: {c['alert']}; font-weight: 600; }}
QLabel[role="badge"] {{ background: {c['sunken']}; color: {c['muted']}; border-radius: 10px; padding: 1px 8px;
    font-size: 12px; font-weight: 600; }}
QLabel[role="badge-alert"] {{ background: {c['alert']}; color: #FFFFFF; border-radius: 10px; padding: 1px 8px;
    font-size: 12px; font-weight: 700; }}
QLabel[role="badge-keep"] {{ background: {c['accent']}; color: {c['accent_text']}; border-radius: 10px;
    padding: 2px 10px; font-size: 12px; font-weight: 700; }}

QFrame#Card {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 12px; }}
QFrame#Card[selected="true"] {{ border: 2px solid {c['accent']}; }}
QFrame#Rule {{ background: {c['border']}; max-height: 1px; min-height: 1px; }}
QFrame#Sidebar {{ background: {c['bg']}; border-right: 1px solid {c['border']}; }}

QPushButton {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 8px;
    padding: 7px 16px; font-weight: 500; }}
QPushButton:hover {{ background: {c['sunken']}; }}
QPushButton:disabled {{ color: {c['faint']}; }}
QPushButton[kind="primary"] {{ background: {c['accent']}; color: {c['accent_text']}; border: none; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {c['accent']}; }}
QPushButton[kind="primary"]:disabled {{ background: {c['sunken']}; color: {c['faint']}; }}
QPushButton[kind="danger"] {{ background: {c['alert']}; color: #FFFFFF; border: none; font-weight: 600; }}
QPushButton[kind="quiet"] {{ background: transparent; border: none; color: {c['accent']}; padding: 4px 6px; }}
QPushButton[kind="quiet"]:hover {{ text-decoration: underline; }}
QPushButton[kind="nav"] {{ background: transparent; border: none; border-radius: 8px; text-align: left;
    padding: 8px 12px; font-weight: 500; color: {c['muted']}; }}
QPushButton[kind="nav"]:hover {{ color: {c['text']}; }}
QPushButton[kind="nav"]:checked {{ background: {c['nav_active']}; color: {c['text']}; font-weight: 600; }}
QToolButton {{ background: transparent; border: none; padding: 6px 4px; font-weight: 600; }}

QSpinBox {{ min-width: 44px; }}
QLineEdit, QComboBox, QSpinBox {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 8px;
    padding: 6px 10px; selection-background-color: {c['select']}; }}
QComboBox QAbstractItemView {{ background: {c['surface']}; border: 1px solid {c['border']};
    selection-background-color: {c['select']}; outline: none; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QCheckBox, QRadioButton {{ spacing: 9px; background: transparent; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {c['faint']}; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; border: 1.5px solid {c['faint']};
    background: {c['surface']}; }}
QCheckBox::indicator {{ border-radius: 4px; }}
QRadioButton::indicator {{ border-radius: 9px; }}
QCheckBox::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; image: url("{check}"); }}
QRadioButton::indicator:checked {{ border: 5px solid {c['accent']}; background: {c['surface']}; width: 8px; height: 8px; }}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{ border-color: {c['border']}; }}
QCheckBox::indicator:checked:disabled {{ background: {c['border']}; border-color: {c['border']}; }}

QTableView, QTreeView, QListWidget {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 10px;
    gridline-color: transparent; selection-background-color: {c['select']}; selection-color: {c['text']};
    alternate-background-color: {c['surface']}; outline: none; }}
QTableView::item, QTreeView::item {{ padding: 4px 6px; border: none; }}
QListWidget::item {{ padding: 8px 10px; border-radius: 6px; }}
QListWidget::item:selected {{ background: {c['select']}; color: {c['text']}; }}
QHeaderView::section {{ background: {c['surface']}; color: {c['muted']}; border: none;
    border-bottom: 1px solid {c['border']}; padding: 6px 6px; font-size: 12px; font-weight: 600; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['border']}; border-radius: 4px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {c['border']}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QProgressBar {{ background: {c['sunken']}; border: none; border-radius: 4px; height: 8px; max-height: 8px;
    text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: 4px; }}
QSplitter::handle {{ background: {c['border']}; }}
QToolTip {{ background: {c['surface']}; color: {c['text']}; border: 1px solid {c['border']}; padding: 6px; }}
QDialog {{ background: {c['bg']}; }}
QMenu {{ background: {c['surface']}; border: 1px solid {c['border']}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {c['select']}; }}
QTextBrowser {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 10px; padding: 8px; }}
"""
