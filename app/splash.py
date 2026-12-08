"""
splash.py - Start-up screens of VU3INI CommMate.

CreditsSplash  rounded window thanking the creators of every component.
               It closes only when OK is clicked (Esc and Alt+F4 are ignored).
TermsSplash    4 x 3 inch rounded window with the circular logo, app name,
               credentials and the full Terms of Use in a scroll box.
               First run (or new terms): scroll to the end, tick, "I Agree".
               Later runs: "OK". "Decline" exits. Every acceptance is recorded.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QFrame, QGraphicsDropShadowEffect,
                               QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from config import (APP_NAME, APP_VERSION, AUTHOR, AUTHOR_CALLSIGN, CONTACT_EMAIL, DATA_DIR,
                    VERSION_LABEL, atomic_write_text, resource_path)
from credits import CREDITS, NO_MODELS_NOTE

TERMS_VERSION = "2.1"
ACCEPTANCE_FILE = DATA_DIR / "terms_acceptance.json"
CREDENTIALS = f"{AUTHOR} ({AUTHOR_CALLSIGN})"


# ----------------------------------------------------------------- terms record
def terms_text() -> str:
    try:
        return resource_path("assets/terms.txt").read_text(encoding="utf-8")
    except OSError:
        return ("The Terms of Use file is missing. The Software is licensed for personal use "
                "only and you alone are responsible for how you use it.")


def _records() -> list:
    try:
        data = json.loads(ACCEPTANCE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def has_accepted_current() -> bool:
    return any(r.get("terms_version") == TERMS_VERSION for r in _records())


def record_acceptance(button: str) -> None:
    recs = _records()
    recs.append({"terms_version": TERMS_VERSION, "app_version": APP_VERSION,
                 "accepted_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                 "button": button})
    atomic_write_text(ACCEPTANCE_FILE, json.dumps(recs[-500:], indent=2))


# ----------------------------------------------------------------- drawing
def circular_logo(src: QPixmap, size: int, ring: str = "#ffffff") -> QPixmap:
    screen = QGuiApplication.primaryScreen()
    dpr = screen.devicePixelRatio() if screen else 1.0
    px = max(8, int(size * dpr))
    out = QPixmap(px, px)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    ring_w = max(2, int(px * 0.04))
    p.setBrush(QColor("#ffffff"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(0, 0, px, px)
    inner = QRectF(ring_w, ring_w, px - 2 * ring_w, px - 2 * ring_w)
    path = QPainterPath()
    path.addEllipse(inner)
    p.setClipPath(path)
    if not src.isNull():
        scaled = src.scaled(int(inner.width()), int(inner.height()),
                            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                            Qt.TransformationMode.SmoothTransformation)
        p.drawPixmap(int(inner.x() + (inner.width() - scaled.width()) / 2),
                     int(inner.y() + (inner.height() - scaled.height()) / 2), scaled)
    p.setClipping(False)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(ring), ring_w))
    p.drawEllipse(QRectF(ring_w / 2, ring_w / 2, px - ring_w, px - ring_w))
    p.end()
    out.setDevicePixelRatio(dpr)
    return out


def _colors(dark: bool) -> dict:
    if dark:
        return dict(bg="#111b21", text="#e9edef", muted="#8696a0", box="#1f2c34",
                    border="#2a3942", accent="#00a884")
    return dict(bg="#ffffff", text="#111b21", muted="#54656f", box="#f6f7f8",
                border="#d1d7db", accent="#008069")


class _RoundedDialog(QDialog):
    """Frameless dialog whose visible card has rounded corners and a shadow."""

    RADIUS = 14

    def __init__(self, width_in: float, height_in: float, dark: bool, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)
        screen = QGuiApplication.primaryScreen()
        # macOS reports 72 logical dpi; use the same 96-per-inch basis as Windows so the
        # screens keep their 4 x 3 inch proportions on both systems.
        dpi = 96.0 if sys.platform == "darwin" else (screen.logicalDotsPerInch() if screen else 96.0)
        self.s = dpi / 96.0
        margin = int(10 * self.s)
        self.setFixedSize(int(width_in * dpi) + 2 * margin, int(height_in * dpi) + 2 * margin)
        c = self.c = _colors(dark)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(margin, margin, margin, margin)
        self.card = QFrame(objectName="card")
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(int(18 * self.s))
        shadow.setOffset(0, int(3 * self.s))
        shadow.setColor(QColor(0, 0, 0, 110))
        self.card.setGraphicsEffect(shadow)
        outer.addWidget(self.card)
        r = self.RADIUS
        self.setStyleSheet(f"""
            QFrame#card {{ background: {c['bg']}; border: 1px solid {c['border']};
                           border-radius: {r}px; }}
            QFrame#band {{ border-top-left-radius: {r}px; border-top-right-radius: {r}px;
                           background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                           stop:0 #075e54, stop:1 #128c7e); }}
            QLabel#name {{ color: #ffffff; font-weight: 700; background: transparent; }}
            QLabel#cred {{ color: #d9fdd3; background: transparent; }}
            QLabel {{ color: {c['text']}; background: transparent; }}
            QLabel#hint {{ color: {c['muted']}; }}
            QPlainTextEdit, QScrollArea#list {{ background: {c['box']}; color: {c['text']};
                border: 1px solid {c['border']}; border-radius: 6px; }}
            QWidget#listInner {{ background: {c['box']}; }}
            QCheckBox {{ color: {c['text']}; }}
            QPushButton {{ border-radius: 5px; padding: {int(3 * self.s)}px {int(12 * self.s)}px;
                font-weight: 600; border: 1px solid {c['border']}; background: {c['box']};
                color: {c['text']}; }}
            QPushButton#primary {{ background: {c['accent']}; color: #ffffff;
                border-color: {c['accent']}; }}
            QPushButton#primary:disabled {{ background: {c['border']}; color: {c['muted']};
                border-color: {c['border']}; }}
        """)
        if screen:
            self.move(screen.availableGeometry().center() - self.rect().center())

    def header(self, logo: QPixmap, title_pt: float = 10.5, logo_px: int = 62) -> QFrame:
        s = self.s
        band = QFrame(objectName="band")
        bl = QHBoxLayout(band)
        bl.setContentsMargins(int(12 * s), int(9 * s), int(12 * s), int(9 * s))
        bl.setSpacing(int(10 * s))
        lg = QLabel()
        size = int(logo_px * s)
        lg.setPixmap(circular_logo(logo, size))
        lg.setFixedSize(size, size)
        bl.addWidget(lg)
        col = QVBoxLayout()
        col.setSpacing(0)
        name = QLabel(APP_NAME, objectName="name")
        f = QFont(name.font())
        f.setPointSizeF(title_pt)
        name.setFont(f)
        cred = QLabel(f"{VERSION_LABEL}<br>Developed by {CREDENTIALS}<br>{CONTACT_EMAIL}",
                      objectName="cred")
        f2 = QFont(cred.font())
        f2.setPointSizeF(7.5)
        cred.setFont(f2)
        col.addWidget(name)
        col.addWidget(cred)
        bl.addLayout(col, 1)
        return band

    # dragging the frameless window
    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):  # noqa: N802
        if getattr(self, "_drag", None) is not None and e.buttons() & Qt.MouseButton.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._drag = None


# ----------------------------------------------------------------- credits
class CreditsSplash(_RoundedDialog):
    """Thank-you screen. Closes only through its OK button."""

    def __init__(self, logo: QPixmap, dark: bool = False, parent=None):
        super().__init__(5.0, 3.6, dark, parent)
        self.setWindowTitle(f"{APP_NAME} - Thank you")
        s = self.s
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header(logo, 12, 70))
        body = QVBoxLayout()
        body.setContentsMargins(int(12 * s), int(7 * s), int(12 * s), int(9 * s))
        body.setSpacing(int(5 * s))
        head = QLabel("<b>Thank you</b> to the people whose work makes CommMate possible:")
        head.setWordWrap(True)
        fh = QFont(head.font())
        fh.setPointSizeF(8.5)
        head.setFont(fh)
        body.addWidget(head)

        area = QScrollArea(objectName="list")
        area.setWidgetResizable(True)
        inner = QWidget(objectName="listInner")
        il = QVBoxLayout(inner)
        il.setContentsMargins(int(8 * s), int(5 * s), int(8 * s), int(5 * s))
        il.setSpacing(int(3 * s))
        small = QFont()
        small.setPointSizeF(7.5)
        for comp, who, what, lic in CREDITS:
            lab = QLabel(f"<b>{comp}</b> by {who}<br><span style='color:{self.c['muted']}'>"
                         f"{what} · {lic}</span>")
            lab.setWordWrap(True)
            lab.setFont(small)
            il.addWidget(lab)
        note = QLabel(f"<i>{NO_MODELS_NOTE}</i>")
        note.setWordWrap(True)
        note.setFont(small)
        il.addWidget(note)
        il.addStretch(1)
        area.setWidget(inner)
        body.addWidget(area, 1)

        row = QHBoxLayout()
        hint = QLabel("Click OK to continue.", objectName="hint")
        hint.setFont(small)
        self.ok_btn = QPushButton("OK", objectName="primary")
        self.ok_btn.setDefault(True)
        self.ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ok_btn.clicked.connect(self.accept)
        row.addWidget(hint, 1)
        row.addWidget(self.ok_btn)
        body.addLayout(row)
        lay.addLayout(body, 1)

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.ok_btn.hasFocus():
            self.accept()
        # Esc and every other key are ignored: only OK closes this screen.

    def reject(self):
        pass                                     # Esc / Alt+F4 do nothing

    def closeEvent(self, e):  # noqa: N802
        if self.result() != QDialog.DialogCode.Accepted:
            e.ignore()


# ----------------------------------------------------------------- terms
class TermsSplash(_RoundedDialog):
    """4 x 3 inch Terms of Use screen. Returns Accepted only when the user agreed."""

    def __init__(self, logo: QPixmap, dark: bool = False, view_only: bool = False, parent=None):
        super().__init__(4.0, 3.0, dark, parent)
        self.view_only = view_only
        self.first_time = not has_accepted_current()
        self.setWindowTitle(f"{APP_NAME} - Terms of Use")
        s = self.s
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header(logo))

        body = QVBoxLayout()
        body.setContentsMargins(int(8 * s), int(5 * s), int(8 * s), int(7 * s))
        body.setSpacing(int(4 * s))
        head = QLabel("<b>Terms of Use &amp; Disclaimer</b> - personal use only")
        fh = QFont(head.font())
        fh.setPointSizeF(8)
        head.setFont(fh)
        body.addWidget(head)
        self.terms = QPlainTextEdit()
        self.terms.setReadOnly(True)
        self.terms.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                           | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.terms.setPlainText(terms_text())
        ft = QFont(self.terms.font())
        ft.setPointSizeF(7)
        self.terms.setFont(ft)
        body.addWidget(self.terms, 1)

        small = QFont()
        small.setPointSizeF(7)
        self.check = QCheckBox("I have read and agree to these Terms")
        self.check.setFont(small)
        self.hint = QLabel("", objectName="hint")
        self.hint.setFont(small)
        self.hint.setWordWrap(True)
        row = QHBoxLayout()
        row.setSpacing(int(6 * s))
        self.decline_btn = QPushButton("Close" if view_only else "Decline")
        self.agree_btn = QPushButton(objectName="primary")
        for b in (self.decline_btn, self.agree_btn):
            b.setFont(small)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.decline_btn.clicked.connect(self.reject)
        self.agree_btn.clicked.connect(self._agree)

        if view_only:
            self.agree_btn.hide()
            self.hint.setText(f"Terms version {TERMS_VERSION}")
        elif self.first_time:
            self.agree_btn.setText("I Agree")
            self.agree_btn.setEnabled(False)
            self.check.setEnabled(False)
            self.hint.setText("Scroll to the end of the Terms to continue.")
            self.check.toggled.connect(self._update)
            self.terms.verticalScrollBar().valueChanged.connect(self._update)
            self.terms.verticalScrollBar().rangeChanged.connect(self._update)
            body.addWidget(self.check)         # decided by mode, never by isHidden()
        else:
            self.agree_btn.setText("OK")
            self.agree_btn.setDefault(True)
            self.hint.setText("By clicking OK you agree to the Terms above.")
        row.addWidget(self.hint, 1)
        row.addWidget(self.decline_btn)
        row.addWidget(self.agree_btn)
        body.addLayout(row)
        lay.addLayout(body, 1)

    def _at_end(self) -> bool:
        sb = self.terms.verticalScrollBar()
        return sb.maximum() == 0 or sb.value() >= sb.maximum() - 2

    def _update(self, *_):
        if self._at_end():
            self.check.setEnabled(True)
            if not self.check.isChecked():
                self.hint.setText("Tick the box, then click I Agree.")
        self.agree_btn.setEnabled(self.check.isEnabled() and self.check.isChecked())
        if self.agree_btn.isEnabled():
            self.hint.setText("By clicking I Agree you accept these Terms.")

    def _agree(self):
        if self.view_only or not self.agree_btn.isEnabled():
            return
        record_acceptance(self.agree_btn.text())
        self.accept()

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key.Key_Escape:
            self.reject()
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._agree()
        else:
            super().keyPressEvent(e)
