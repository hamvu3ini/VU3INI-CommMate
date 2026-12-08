"""theme.py - Dark / light Qt style sheets for VU3INI CommMate, with user accent and fonts."""
from __future__ import annotations

PALETTES = {
    "dark": dict(
        bg="#0b141a", surface="#111b21", surface2="#1f2c34", surface3="#2a3942",
        text="#e9edef", muted="#8696a0", border="#2a3942", accent="#00a884",
        accent_hover="#06cf9c", accent_text="#0b141a", danger="#f15c6d",
        warn="#ffb02e", info="#53bdeb", bubble="#005c4b", bubble_text="#e9edef",
        select="#2a3942", invalid_row="#3b1f24"),
    "light": dict(
        bg="#eef1f4", surface="#ffffff", surface2="#f6f7f8", surface3="#e9edef",
        text="#111b21", muted="#54656f", border="#d1d7db", accent="#008069",
        accent_hover="#017561", accent_text="#ffffff", danger="#d42a3c",
        warn="#b36b00", info="#027eb5", bubble="#d9fdd3", bubble_text="#111b21",
        select="#d9fdd3", invalid_row="#fde4e6"),
}

QSS = """
* {{ font-family: {font_family}; font-size: {font_size}pt; }}
QMainWindow, QDialog, QWidget#central {{ background: {bg}; color: {text}; }}
QWidget {{ color: {text}; }}
QToolTip {{ background: {surface3}; color: {text}; border: 1px solid {border}; padding: 4px; }}

QFrame#header {{ background: {surface}; border-bottom: 1px solid {border}; }}
QLabel#appTitle {{ font-size: 15pt; font-weight: 600; }}
QLabel#appSubtitle, QLabel[muted="true"] {{ color: {muted}; }}
QLabel#footerCredit {{ color: {muted}; font-weight: 600; padding-right: 8px; }}
QStatusBar {{ background: {surface}; border-top: 1px solid {border}; color: {muted}; }}
QStatusBar::item {{ border: none; }}

QTabWidget::pane {{ border: none; background: {bg}; }}
QTabBar::tab {{ background: transparent; color: {muted}; padding: 10px 18px; border: none;
               border-bottom: 3px solid transparent; font-weight: 600; }}
QTabBar::tab:selected {{ color: {accent}; border-bottom: 3px solid {accent}; }}
QTabBar::tab:hover {{ color: {text}; }}

QFrame[card="true"] {{ background: {surface}; border: 1px solid {border}; border-radius: 10px; }}
QGroupBox {{ background: {surface}; border: 1px solid {border}; border-radius: 10px;
            margin-top: 14px; padding: 14px 12px 12px 12px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {accent}; }}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {surface2}; border: 1px solid {border}; border-radius: 6px; padding: 6px 8px;
    selection-background-color: {accent}; selection-color: {accent_text}; }}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus {{ border: 1px solid {accent}; }}
QLineEdit[invalid="true"] {{ border: 1px solid {danger}; }}
QComboBox QAbstractItemView {{ background: {surface}; border: 1px solid {border};
    selection-background-color: {select}; selection-color: {text}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}

QPushButton {{ background: {surface3}; border: 1px solid {border}; border-radius: 6px;
              padding: 7px 14px; font-weight: 600; }}
QPushButton:hover {{ border-color: {accent}; }}
QPushButton:disabled {{ color: {muted}; background: {surface2}; border-color: {surface2}; }}
QPushButton[kind="primary"] {{ background: {accent}; color: {accent_text}; border: 1px solid {accent}; }}
QPushButton[kind="primary"]:hover {{ background: {accent_hover}; }}
QPushButton[kind="primary"]:disabled {{ background: {surface3}; color: {muted}; border-color: {surface3}; }}
QPushButton[kind="danger"] {{ color: {danger}; }}
QPushButton[kind="danger"]:hover {{ border-color: {danger}; }}
QPushButton[kind="chip"] {{ background: transparent; border: none; padding: 0 4px; color: {muted}; font-size: 11pt; }}
QPushButton[kind="chip"]:hover {{ color: {danger}; }}
QPushButton[kind="link"] {{ background: transparent; border: none; color: {info}; padding: 2px; font-weight: 400; }}
QPushButton[kind="link"]:hover {{ text-decoration: underline; }}
QToolButton {{ background: {surface3}; border: 1px solid {border}; border-radius: 6px; padding: 5px 9px; }}
QToolButton:hover {{ border-color: {accent}; }}
QToolButton[kind="emoji"] {{ background: transparent; border: none; font-size: 15pt; padding: 2px; }}
QToolButton[kind="emoji"]:hover {{ background: {surface3}; }}

QFrame#chip {{ background: {surface3}; border: 1px solid {border}; border-radius: 14px; }}
QLabel#badge {{ border-radius: 11px; padding: 3px 12px; font-weight: 700; }}
QLabel#badge[tone="ok"] {{ background: {accent}; color: {accent_text}; }}
QLabel#badge[tone="wait"] {{ background: {warn}; color: #111b21; }}
QLabel#badge[tone="off"] {{ background: {surface3}; color: {muted}; }}
QLabel#badge[tone="err"] {{ background: {danger}; color: #ffffff; }}
QFrame#qrFrame {{ background: #ffffff; border-radius: 12px; border: 1px solid {border}; }}
QLabel#qrLabel {{ color: #54656f; background: #ffffff; }}
QLabel#bubble {{ background: {bubble}; color: {bubble_text}; border-radius: 10px; padding: 10px 12px; }}
QFrame#previewPane {{ background: {surface2}; border-radius: 10px; border: 1px solid {border}; }}

QFrame[stat="true"] {{ background: {surface}; border: 1px solid {border}; border-radius: 10px; }}
QLabel[role="statValue"] {{ font-size: 18pt; font-weight: 700; }}
QLabel[role="statLabel"] {{ color: {muted}; font-size: 9pt; }}
QLabel[tone="ok"] {{ color: {accent}; }}
QLabel[tone="err"] {{ color: {danger}; }}
QLabel[tone="warn"] {{ color: {warn}; }}
QLabel[tone="info"] {{ color: {info}; }}

QTableWidget, QTableView {{ background: {surface}; alternate-background-color: {surface2};
    gridline-color: {border}; border: 1px solid {border}; border-radius: 8px;
    selection-background-color: {select}; selection-color: {text}; }}
QHeaderView::section {{ background: {surface2}; color: {muted}; border: none;
    border-bottom: 1px solid {border}; padding: 6px; font-weight: 600; }}
QTableCornerButton::section {{ background: {surface2}; border: none; }}

QProgressBar {{ background: {surface3}; border: none; border-radius: 7px; height: 14px;
               text-align: center; color: {text}; font-size: 8pt; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 7px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {surface3}; border-radius: 5px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {surface3}; border-radius: 5px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QSplitter::handle {{ background: {bg}; }}
QMenu {{ background: {surface}; border: 1px solid {border}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {select}; }}
QCheckBox::indicator {{ width: 16px; height: 16px; }}
QLabel#infoIcon {{ color: {info}; font-size: 9pt; font-weight: 700; padding: 0 2px; }}
QLabel#infoIcon:hover {{ color: {accent}; }}
QMenuBar {{ background: {surface}; border-bottom: 1px solid {border}; }}
QMenuBar::item {{ padding: 5px 10px; background: transparent; }}
QMenuBar::item:selected {{ background: {select}; border-radius: 4px; }}
QListWidget {{ background: {surface}; border: 1px solid {border}; border-radius: 8px; }}
QListWidget::item {{ padding: 7px 10px; }}
QListWidget::item:selected {{ background: {select}; color: {text}; }}
QTextEdit {{ background: {surface2}; border: 1px solid {border}; border-radius: 6px; padding: 4px; }}
QRadioButton {{ spacing: 6px; }}
"""


HEX = __import__("re").compile(r"^#[0-9a-fA-F]{6}$")


def _shade(hex_color: str, factor: float) -> str:
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    f = (lambda c: max(0, min(255, int(c * factor))))
    return f"#{f(r):02x}{f(g):02x}{f(b):02x}"


def palette(mode: str, accent: str = "") -> dict:
    pal = dict(PALETTES["dark" if mode == "dark" else "light"])
    if accent and HEX.match(accent):
        pal["accent"] = accent
        pal["accent_hover"] = _shade(accent, 1.18 if mode == "dark" else 0.85)
    return pal


def stylesheet(mode: str, accent: str = "", font_family: str = "", font_size: int = 10) -> str:
    fam = ('"' + font_family.replace('"', "") + '", ') if font_family else ""
    fam += ('"Segoe UI", ".AppleSystemUIFont", "Helvetica Neue", "Segoe UI Emoji", '
            '"Apple Color Emoji", "Nirmala UI", "Kohinoor Bangla", "Bangla Sangam MN", '
            '"Noto Sans", sans-serif')
    size = font_size if isinstance(font_size, int) and 7 <= font_size <= 20 else 10
    return QSS.format(font_family=fam, font_size=size, **palette(mode, accent))


def color(mode: str, key: str, accent: str = "") -> str:
    return palette(mode, accent)[key]
