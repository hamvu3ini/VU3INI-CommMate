"""
main.py - VU3INI CommMate: personalised WhatsApp and email messages.

Entry point and main window. Developed by Sasanka Boruah (VU3INI).
"""
from __future__ import annotations

import base64
import dataclasses
import html as htmlmod
import logging
import logging.handlers
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

import config  # noqa: F401  (sets PLAYWRIGHT_BROWSERS_PATH first)
from config import (APP_ID, APP_NAME, APP_VERSION, AUTHOR, AUTHOR_CALLSIGN, BUILD_DATE,
                    CONTACT_EMAIL, DATA_DIR, LOG_DIR, PAIRED_FLAG, VERSION_LABEL, Settings,
                    app_dir, migrate_from_wamultisender, resource_path)

from PySide6.QtCore import QEvent, QLocale, QLockFile, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QFont, QGuiApplication, QIcon,
                           QKeySequence, QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox,
                               QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSpinBox,
                               QSplitter, QStatusBar, QTableWidget, QTableWidgetItem, QTabWidget,
                               QTextBrowser, QToolButton, QVBoxLayout, QWidget, QWidgetAction)

import infotips
import theme
import updater
from auth import AuthError, AuthManager, password_problems
from channels import EmailChannel, WhatsAppChannel
from contacts import (Recipient, available_tags, load_recipients, make_recipient,
                      render_message, revalidate, unknown_tags, write_sample_csv)
from credits import CREDITS, NO_MODELS_NOTE
from email_engine import AccountStore, EmailAccount, EmailSession, build_message
from email_ui import EmailAccountDialog, EmailTab
from help_viewer import HelpDialog
from infotips import attach_info_icons, set_shown, tip, tip_action
from prefs_dialog import PreferencesDialog
from queue_manager import Callbacks, Counts, JobStatus, QueueManager, RunState
from splash import CreditsSplash, TermsSplash, circular_logo
from whatsapp_engine import MEDIA_EXT, SUPPORTED_EXT, EngineState, WhatsAppEngine
from workers import BackgroundTask

log = logging.getLogger("app")

EMOJIS = ("😀 😃 😄 😁 😊 😇 🙂 😉 😍 🥰 😘 😎 🤩 🥳 🤗 🤔 😅 😂 🤣 😢 😭 🙏 👍 👏 🙌 💪 "
          "👋 🤝 ✌️ 👌 ❤️ 💚 💙 💯 ✅ ❌ ⚠️ ⭐ ✨ 🔥 🎉 🎊 🎁 🎂 🌸 🌺 🌹 ☀️ 🌙 📢 📌 📍 "
          "📅 ⏰ 📞 📱 💬 📧 📎 📄 📝 🏠 🏫 🎓 📚 🇮🇳").split()
TAB_HELP = ["connect", "recipients", "compose", "email", "send"]


# ============================================================================ helpers
def load_logo() -> QPixmap:
    for p in (app_dir() / "assets" / "logo.png", resource_path("assets/logo.png")):
        if p.is_file():
            pm = QPixmap(str(p))
            if not pm.isNull():
                return pm
    try:
        from assets_b64 import LOGO_PNG_B64
        pm = QPixmap()
        pm.loadFromData(base64.b64decode(LOGO_PNG_B64))
        return pm
    except (ImportError, ValueError):
        return QPixmap()


def set_prop(widget: QWidget, name: str, value) -> None:
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def button(text: str, kind: str | None = None, info: str = "") -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    if info:
        tip(b, info)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def muted(text: str, wrap: bool = True) -> QLabel:
    lab = QLabel(text)
    lab.setProperty("muted", True)
    lab.setWordWrap(wrap)
    return lab


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} h {m} min"
    if m:
        return f"{m} min {s} s"
    return f"{s} s"


def system_is_dark() -> bool:
    try:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except AttributeError:
        return False


def effective_theme(settings: Settings) -> str:
    mode = settings.get("theme")
    return ("dark" if system_is_dark() else "light") if mode == "system" else mode


def apply_app_style(settings: Settings) -> str:
    mode = effective_theme(settings)
    QApplication.instance().setStyleSheet(theme.stylesheet(
        mode, settings.get("accent"), settings.get("ui_font_family"),
        int(settings.get("ui_font_size"))))
    return mode


def region_items() -> list[tuple[str, str]]:
    import phonenumbers
    items = []
    for code in sorted(phonenumbers.SUPPORTED_REGIONS):
        try:
            name = QLocale.territoryToString(QLocale.codeToTerritory(code))
        except (TypeError, ValueError):
            name = code
        items.append((f"{name} ({code}) +{phonenumbers.country_code_for_region(code)}", code))
    return sorted(items, key=lambda t: t[0].lower())


class Bridge(QObject):
    """Marshals callbacks from worker threads onto the Qt GUI thread."""
    engine_state = Signal(object, str)
    qr = Signal(bytes)
    engine_log = Signal(str)
    job = Signal(int, str, str, str)
    progress = Signal(object)
    run_state = Signal(object, str)
    run_log = Signal(str)
    wait = Signal(int, str)


class IdleWatcher(QObject):
    """Tracks the time of the last mouse/keyboard input for auto-lock."""

    def __init__(self):
        super().__init__()
        self.last = time.monotonic()

    def eventFilter(self, obj, ev):  # noqa: N802
        if ev.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress,
                         QEvent.Type.MouseMove, QEvent.Type.Wheel):
            self.last = time.monotonic()
        return False


# ============================================================================ login
class LoginDialog(QDialog):
    def __init__(self, auth: AuthManager, logo: QPixmap, parent=None):
        super().__init__(parent)
        self.auth = auth
        self.setWindowTitle(f"{APP_NAME} - Unlock")
        self.setModal(True)
        self.setMinimumWidth(430)
        self._lock_timer = QTimer(self)
        self._lock_timer.setInterval(1000)
        self._lock_timer.timeout.connect(self._tick_lock)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(32, 26, 32, 22)
        lay.setSpacing(10)
        if not logo.isNull():
            lg = QLabel()
            lg.setPixmap(circular_logo(logo, 92))
            lg.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lay.addWidget(lg)
        title = QLabel(APP_NAME, objectName="appTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(title)
        self.subtitle = muted("")
        self.subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.subtitle)
        self.pw = tip(QLineEdit(), "Your master password. It protects the linked WhatsApp, "
                                   "your email account and your lists on this PC.")
        self.pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.pw.setPlaceholderText("Master password")
        self.confirm = tip(QLineEdit(), "Type the same password again.")
        self.confirm.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm.setPlaceholderText("Confirm master password")
        self.show_box = tip(QCheckBox("Show password"), "Show the password while you type it.")
        self.show_box.toggled.connect(self._toggle_show)
        self.hint = muted("")
        self.error = QLabel("")
        self.error.setProperty("tone", "err")
        self.error.setWordWrap(True)
        for w in (self.pw, self.confirm, self.show_box, self.hint, self.error):
            lay.addWidget(w)
        self.ok_btn = button("Unlock", "primary", "Check the password and open CommMate.")
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self._submit)
        lay.addWidget(self.ok_btn)
        self.reset_btn = button("Forgot password? Reset application...", "link",
                                "Removes the master password, the WhatsApp link and the saved "
                                "email sign-in so you can start again. Lists and reports stay.")
        self.reset_btn.clicked.connect(self._reset)
        lay.addWidget(self.reset_btn, alignment=Qt.AlignmentFlag.AlignCenter)
        foot = muted(f"{VERSION_LABEL}  ·  Developed by {AUTHOR} ({AUTHOR_CALLSIGN})")
        foot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(foot)
        self.pw.textChanged.connect(self._update_hint)
        self.pw.returnPressed.connect(self._submit)
        self.confirm.returnPressed.connect(self._submit)
        attach_info_icons(self)
        self._configure()
        self._tick_lock()

    def _configure(self):
        self.first_run = not self.auth.is_initialized()
        set_shown(self.confirm, self.first_run)
        self.reset_btn.setVisible(not self.first_run)
        self.ok_btn.setText("Create password && continue" if self.first_run else "Unlock")
        self.subtitle.setText("Welcome. Create a master password to protect this app, your "
                              "linked WhatsApp and your email account." if self.first_run
                              else "Enter your master password to continue.")
        self.pw.clear()
        self.confirm.clear()
        self.error.clear()
        self._update_hint()
        self.pw.setFocus()

    def _toggle_show(self, on: bool):
        mode = QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password
        self.pw.setEchoMode(mode)
        self.confirm.setEchoMode(mode)

    def _update_hint(self):
        if self.first_run:
            probs = password_problems(self.pw.text())
            self.hint.setText("Needs " + ", ".join(probs) + "." if probs else "Password looks good.")
        else:
            self.hint.setText("")
        self.hint.setVisible(bool(self.hint.text()))

    def _tick_lock(self):
        if self.first_run:
            return
        wait = self.auth.lockout_remaining()
        self.ok_btn.setEnabled(wait == 0)
        if wait:
            self.error.setText(f"Too many failed attempts. Try again in {wait} s.")
            if not self._lock_timer.isActive():
                self._lock_timer.start()
        elif self._lock_timer.isActive():
            self._lock_timer.stop()
            self.error.clear()

    def _submit(self):
        if not self.ok_btn.isEnabled():
            return
        pw = self.pw.text()
        try:
            if self.first_run:
                if pw != self.confirm.text():
                    self.error.setText("The two passwords do not match.")
                    return
                self.auth.set_initial_password(pw)
                log.info("Master password created")
                self.accept()
            elif self.auth.verify(pw):
                log.info("Unlocked")
                self.accept()
            else:
                log.warning("Failed unlock attempt")
                self.error.setText("Incorrect password.")
                self.pw.selectAll()
                self._tick_lock()
        except AuthError as exc:
            self.error.setText(str(exc))
            self._tick_lock()

    def _reset(self):
        if QMessageBox.warning(
                self, "Reset application",
                "Resetting removes the master password, the linked WhatsApp session and the "
                "saved email sign-in. Recipient files and reports are kept.\n\nContinue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        text, ok = QInputDialog.getText(self, "Confirm reset", "Type RESET to confirm:")
        if ok and text.strip().upper() == "RESET":
            self.auth.reset_application()
            AccountStore().forget_secrets()
            log.warning("Application reset by user")
            self._configure()
            QMessageBox.information(self, "Reset complete", "Please create a new master password.")


# ============================================================================ main window
class MainWindow(QMainWindow):
    COL_NUM, COL_PHONE, COL_WA, COL_EMAIL, COL_NAME, COL_V1, COL_V2, COL_MORE, COL_WAOK, COL_EMOK = range(10)
    D_NUM, D_TIME, D_TARGET, D_NAME, D_STATUS, D_DETAIL = range(6)

    def __init__(self, settings: Settings, auth: AuthManager, logo: QPixmap, idle: IdleWatcher):
        super().__init__()
        self.settings = settings
        self.auth = auth
        self.logo = logo
        self.idle = idle
        self.recipients: list[Recipient] = []
        self.attachment: str | None = None
        self._updating_table = False
        self._last_counts: Counts | None = None
        self._help: HelpDialog | None = None
        self._tasks = []
        self.account_store = AccountStore()
        self.email_account: EmailAccount = self.account_store.load()

        self.bridge = Bridge()
        self.engine = WhatsAppEngine(
            settings,
            on_state=lambda s, i: self.bridge.engine_state.emit(s, i),
            on_qr=lambda png: self.bridge.qr.emit(png),
            on_log=lambda m: self.bridge.engine_log.emit(m))
        self.queue = QueueManager(settings, Callbacks(
            on_job=lambda j: self.bridge.job.emit(j.index, j.status.value, j.detail, j.timestamp),
            on_progress=lambda c: self.bridge.progress.emit(dataclasses.replace(c)),
            on_state=lambda s, i: self.bridge.run_state.emit(s, i),
            on_log=lambda m: self.bridge.run_log.emit(m),
            on_wait=lambda s, r: self.bridge.wait.emit(s, r)))
        self.bridge.engine_state.connect(self._on_engine_state)
        self.bridge.qr.connect(self._on_qr)
        self.bridge.engine_log.connect(self._log)
        self.bridge.job.connect(self._on_job)
        self.bridge.progress.connect(self._on_progress)
        self.bridge.run_state.connect(self._on_run_state)
        self.bridge.run_log.connect(self._log)
        self.bridge.wait.connect(self._on_wait)

        self.setWindowTitle(f"{APP_NAME}  {VERSION_LABEL}")
        if not logo.isNull():
            self.setWindowIcon(QIcon(logo))
        self.resize(1220, 800)
        self.setMinimumSize(1000, 660)
        self._build_menu()
        central = QWidget(objectName="central")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self._build_connection_tab(), "  Connection  ")
        self.tabs.addTab(self._build_recipients_tab(), "  Recipients  ")
        self.tabs.addTab(self._build_composer_tab(), "  WhatsApp message  ")
        self.email_tab = EmailTab(self)
        self.tabs.addTab(self.email_tab, "  Email  ")
        self.tabs.addTab(self._build_dispatch_tab(), "  Dispatch  ")
        self.tabs.setTabToolTip(0, "Link your WhatsApp by scanning a QR code.")
        self.tabs.setTabToolTip(1, "Load or type the people you want to message.")
        self.tabs.setTabToolTip(2, "Write the WhatsApp message and choose an attachment.")
        self.tabs.setTabToolTip(3, "Set up your email account and write the email.")
        self.tabs.setTabToolTip(4, "Choose WhatsApp or Email, then start, pause or stop.")
        root.addWidget(self.tabs, 1)
        self.setCentralWidget(central)
        self._build_footer()
        if settings.get("restore_last_tab"):
            self.tabs.setCurrentIndex(min(4, max(0, int(settings.get("last_tab")))))
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.apply_preferences()
        self._on_engine_state(EngineState.DISCONNECTED, "")
        self._on_progress(Counts())
        self._refresh_recipient_summary()
        self._update_preview()
        self._update_estimate()
        self.email_tab.refresh_recipients()
        attach_info_icons(self)

        self._lock_check = QTimer(self)
        self._lock_check.setInterval(15000)
        self._lock_check.timeout.connect(self._auto_lock_tick)
        self._lock_check.start()
        if PAIRED_FLAG.exists():
            QTimer.singleShot(500, self._pair)

    # ------------------------------------------------------------------ menu
    def _build_menu(self) -> None:
        mb = self.menuBar()

        def act(menu, text, fn, info, shortcut=None):
            a = QAction(text, self)
            tip_action(a, info)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.triggered.connect(fn)
            menu.addAction(a)
            return a

        f = mb.addMenu("&File")
        f.setToolTipsVisible(True)
        act(f, "Import recipients...", self._import_file,
            "Load a CSV or Excel list of recipients.", "Ctrl+O")
        act(f, "Save sample template...", self._save_sample,
            "Save an example CSV with the right column names.")
        self.act_export = act(f, "Export delivery report...", self._export_report,
                              "Save the result of the last run as a CSV file.", "Ctrl+S")
        f.addSeparator()
        act(f, "Preferences...", self.show_prefs, "Change every option of CommMate.", "Ctrl+,")
        act(f, "Lock", self.lock_app, "Hide everything until the master password is typed.",
            "Ctrl+L")
        f.addSeparator()
        act(f, "Exit", self.close, "Close CommMate.", "Alt+F4")

        t = mb.addMenu("&Tools")
        t.setToolTipsVisible(True)
        act(t, "Email account / outgoing server...", self.configure_email,
            "Set the sender address and SMTP server, Automatic or Manual.")
        act(t, "Send test email to myself", self.send_test_email,
            "Send one personalised email to your own address.")
        t.addSeparator()
        act(t, "Pair WhatsApp", self._pair, "Show the QR code to link WhatsApp.")
        act(t, "Unlink WhatsApp", self._logout, "Log out of WhatsApp on this PC.")
        t.addSeparator()
        act(t, "Check for updates...", self.check_updates_manual,
            "Ask GitHub whether a newer CommMate exists. Nothing installs by itself.")
        act(t, "Open data folder", lambda: self.open_path(DATA_DIR),
            "Show CommMate's settings and logs folder.")
        act(t, "Open reports folder", lambda: self.open_path(self.settings.folder("reports_dir")),
            "Show the folder with saved delivery reports.")

        h = mb.addMenu("&Help")
        h.setToolTipsVisible(True)
        act(h, "User guide", lambda: self.show_help(TAB_HELP[self.tabs.currentIndex()]),
            "Full step-by-step help with search.", "F1")
        act(h, "Terms of Use", self.show_terms, "Read the Terms of Use you accepted.")
        act(h, "Thanks and credits", self.show_credits,
            "The creators of every library and tool used in CommMate.")
        h.addSeparator()
        act(h, "About VU3INI CommMate", self.show_about,
            "Version, developer and contact email.")

    # ------------------------------------------------------------------ header / footer
    def _build_header(self) -> QWidget:
        hdr = QFrame(objectName="header")
        lay = QHBoxLayout(hdr)
        lay.setContentsMargins(16, 8, 16, 8)
        logo = QLabel()
        if not self.logo.isNull():
            logo.setPixmap(circular_logo(self.logo, 52))
        lay.addWidget(logo)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(QLabel(APP_NAME, objectName="appTitle"))
        titles.addWidget(QLabel("Personalised WhatsApp messages and emails, one at a time",
                                objectName="appSubtitle"))
        lay.addLayout(titles)
        lay.addStretch(1)
        theme_btn = tip(QToolButton(), "Switch between light, dark or the Windows setting.")
        theme_btn.setText("Theme")
        theme_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(theme_btn)
        for label, mode in (("Follow Windows", "system"), ("Light", "light"), ("Dark", "dark")):
            a = menu.addAction(label)
            a.triggered.connect(lambda _=False, m=mode: self._set_theme(m))
        theme_btn.setMenu(menu)
        prefs = tip(QToolButton(), "Open Preferences: every customisable option.")
        prefs.setText("Preferences")
        prefs.clicked.connect(self.show_prefs)
        helpb = tip(QToolButton(), "Open the searchable user guide (F1).")
        helpb.setText("Help")
        helpb.clicked.connect(lambda: self.show_help(TAB_HELP[self.tabs.currentIndex()]))
        lock = tip(QToolButton(), "Lock CommMate. The master password is needed to continue.")
        lock.setText("Lock")
        lock.clicked.connect(self.lock_app)
        for w in (theme_btn, prefs, helpb, lock):
            lay.addWidget(w)
        return hdr

    def _build_footer(self) -> None:
        sb = QStatusBar()
        sb.setSizeGripEnabled(False)
        left = QWidget()
        ll = QHBoxLayout(left)
        ll.setContentsMargins(8, 0, 0, 0)
        ll.setSpacing(8)
        self.foot_dot = QLabel("●")
        self.foot_conn = QLabel("WhatsApp: Disconnected")
        self.foot_mail = QLabel("")
        self.foot_counts = QLabel("")
        for i, w in enumerate((self.foot_dot, self.foot_conn, self.foot_mail, self.foot_counts)):
            if i >= 2:
                sep = QLabel("│")
                sep.setProperty("muted", True)
                ll.addWidget(sep)
            ll.addWidget(w)
        ll.addStretch(1)
        sb.addWidget(left, 1)
        sb.addPermanentWidget(QLabel(f"{VERSION_LABEL}   ·   Developed by {AUTHOR}",
                                     objectName="footerCredit"))
        self.setStatusBar(sb)

    # ------------------------------------------------------------------ connection tab
    def _build_connection_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(24)
        left = QFrame()
        left.setProperty("card", True)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(22, 20, 22, 20)
        ll.setSpacing(12)
        h = QLabel("WhatsApp connection")
        h.setStyleSheet("font-size: 13pt; font-weight: 600;")
        ll.addWidget(h)
        row = QHBoxLayout()
        row.addWidget(QLabel("Status:"))
        self.badge = QLabel("Disconnected", objectName="badge")
        row.addWidget(self.badge)
        row.addStretch(1)
        ll.addLayout(row)
        self.conn_info = muted("")
        ll.addWidget(self.conn_info)
        btns = QHBoxLayout()
        self.pair_btn = button("Initialize / Pair WhatsApp", "primary",
                               "Starts the built-in browser and shows a QR code. Scan it with "
                               "WhatsApp on your phone (Linked devices > Link a device).")
        self.pair_btn.clicked.connect(self._pair)
        self.logout_btn = button("Unlink / Logout", "danger",
                                 "Logs out of WhatsApp on this PC and deletes the saved session.")
        self.logout_btn.clicked.connect(self._logout)
        btns.addWidget(self.pair_btn)
        btns.addWidget(self.logout_btn)
        btns.addStretch(1)
        ll.addLayout(btns)
        steps = QLabel(
            "<b>How to link</b><ol style='margin-left:-20px'>"
            "<li>Click <i>Initialize / Pair WhatsApp</i> and wait for the QR code.</li>"
            "<li>On your phone open WhatsApp, then <b>Settings</b> (or the menu) &gt; "
            "<b>Linked devices</b> &gt; <b>Link a device</b>.</li>"
            "<li>Point the phone at the QR code on the right.</li></ol>"
            "The link is remembered on this PC until you log out here or on the phone.")
        steps.setWordWrap(True)
        steps.setTextFormat(Qt.TextFormat.RichText)
        ll.addWidget(steps)
        ll.addWidget(muted("Personal use only. Message only people who expect to hear from "
                           "you. WhatsApp may restrict numbers that send unwanted messages."))
        ll.addStretch(1)
        lay.addWidget(left, 1)
        right = QVBoxLayout()
        right.addStretch(1)
        self.qr_frame = QFrame(objectName="qrFrame")
        self.qr_frame.setFixedSize(340, 340)
        qf = QVBoxLayout(self.qr_frame)
        self.qr_label = QLabel("QR code will appear here", objectName="qrLabel")
        self.qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr_label.setWordWrap(True)
        qf.addWidget(self.qr_label)
        right.addWidget(self.qr_frame, alignment=Qt.AlignmentFlag.AlignCenter)
        self.qr_caption = muted("")
        self.qr_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right.addWidget(self.qr_caption)
        right.addStretch(1)
        lay.addLayout(right, 1)
        return w

    # ------------------------------------------------------------------ recipients tab
    def _build_recipients_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(10)
        add = QGroupBox("Add a recipient")
        g = QGridLayout(add)
        self.region_combo = tip(QComboBox(), "Country used for phone numbers typed without a "
                                             "+country code.")
        self.region_combo.setMinimumWidth(220)
        for label, code in region_items():
            self.region_combo.addItem(label, code)
        self.region_combo.setCurrentIndex(max(0, self.region_combo.findData(
            self.settings.get("default_region"))))
        self.region_combo.currentIndexChanged.connect(self._region_changed)
        self.in_phone = tip(QLineEdit(placeholderText="Phone, e.g. +91 98765 43210"),
                            "WhatsApp number. Leave empty for email-only recipients.")
        self.in_email = tip(QLineEdit(placeholderText="Email, e.g. asha@example.com"),
                            "Email address. Leave empty for WhatsApp-only recipients.")
        self.in_name = tip(QLineEdit(placeholderText="Name"), "Used for the {Name} tag.")
        self.in_v1 = tip(QLineEdit(placeholderText="Var1"), "Used for the {Var1} tag.")
        self.in_v2 = tip(QLineEdit(placeholderText="Var2"), "Used for the {Var2} tag.")
        self.add_btn = button("+ Add", "primary", "Add this person to the list (or press Enter).")
        self.add_btn.clicked.connect(self._add_manual)
        for e in (self.in_phone, self.in_email, self.in_name, self.in_v1, self.in_v2):
            e.returnPressed.connect(self._add_manual)
        self.in_phone.textChanged.connect(self._live_validate)
        self.in_email.textChanged.connect(self._live_validate)
        self.phone_hint = muted("")
        g.addWidget(QLabel("Default country"), 0, 0)
        g.addWidget(self.region_combo, 0, 1)
        g.addWidget(self.in_phone, 0, 2)
        g.addWidget(self.in_email, 0, 3)
        g.addWidget(self.in_name, 1, 0, 1, 2)
        g.addWidget(self.in_v1, 1, 2)
        g.addWidget(self.in_v2, 1, 3)
        g.addWidget(self.add_btn, 0, 4, 2, 1)
        g.addWidget(self.phone_hint, 2, 0, 1, 5)
        g.setColumnStretch(2, 1)
        g.setColumnStretch(3, 1)
        lay.addWidget(add)

        bar = QHBoxLayout()
        b_imp = button("Import CSV / Excel...", "primary",
                       "Load a list. Columns: Phone and/or Email, Name, Var1, Var2... Any other "
                       "column becomes a merge tag too.")
        b_imp.clicked.connect(self._import_file)
        b_paste = button("Paste...", info="Paste one person per line: phone or email, name, "
                                          "var1, var2 (comma or tab separated).")
        b_paste.clicked.connect(self._paste_numbers)
        b_sample = button("Save sample template...", info="Save an example CSV with the right "
                                                          "column names.")
        b_sample.clicked.connect(self._save_sample)
        b_rm = button("Remove selected", info="Delete the selected rows.")
        b_rm.clicked.connect(self._remove_selected)
        b_inv = button("Remove invalid", info="Delete rows that have neither a valid phone "
                                              "number nor a valid email address.")
        b_inv.clicked.connect(self._remove_invalid)
        b_clr = button("Clear all", "danger", "Delete every recipient from the list.")
        b_clr.clicked.connect(self._clear_recipients)
        for b in (b_imp, b_paste, b_sample):
            bar.addWidget(b)
        bar.addStretch(1)
        for b in (b_rm, b_inv, b_clr):
            bar.addWidget(b)
        lay.addLayout(bar)

        self.rec_table = QTableWidget(0, 10)
        self.rec_table.setHorizontalHeaderLabels(
            ["#", "Phone (as entered)", "WhatsApp number", "Email", "Name", "Var1", "Var2",
             "Other columns", "WhatsApp", "Email check"])
        hh = self.rec_table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(self.COL_EMOK, QHeaderView.ResizeMode.Stretch)
        for col, wd in ((0, 46), (1, 140), (2, 150), (3, 200), (4, 140), (5, 110), (6, 110),
                        (7, 150), (8, 140)):
            self.rec_table.setColumnWidth(col, wd)
        self.rec_table.verticalHeader().setVisible(False)
        self.rec_table.setAlternatingRowColors(True)
        self.rec_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rec_table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                       | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.rec_table.itemChanged.connect(self._rec_item_changed)
        tip(self.rec_table, "Everyone you might message. Double-click Phone, Email, Name, Var1 or "
                            "Var2 to edit. Red rows have neither a valid number nor a valid "
                            "address and are skipped.")
        lay.addWidget(self.rec_table, 1)
        self.rec_summary = muted("", wrap=False)
        lay.addWidget(self.rec_summary)
        return w

    # ------------------------------------------------------------------ whatsapp composer
    def _build_composer_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(20, 14, 20, 14)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        tools = QHBoxLayout()
        tools.addWidget(QLabel("Insert:"))
        for tag in ("{Name}", "{Var1}", "{Var2}", "{Phone}"):
            b = tip(QToolButton(), f"Insert {tag}; it is replaced by each recipient's value.")
            b.setText(tag)
            b.clicked.connect(lambda _=False, t=tag: self._insert_text(t))
            tools.addWidget(b)
        self.emoji_btn = tip(QToolButton(), "Insert an emoji. Windows + . (Ctrl+Cmd+Space "
                                            "on a Mac) opens the full emoji panel.")
        self.emoji_btn.setText("😀 Emoji")
        self.emoji_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.emoji_btn.setMenu(self._emoji_menu())
        tools.addWidget(self.emoji_btn)
        tools.addStretch(1)
        ll.addLayout(tools)
        self.msg_edit = tip(QPlainTextEdit(), "The WhatsApp message. Line breaks and emoji are "
                                              "kept. *bold*, _italic_ and ~strike~ work as in "
                                              "WhatsApp.")
        self.msg_edit.setPlaceholderText("Hello {Name|there},\nYour appointment is in {Var1} "
                                         "on {Var2}.")
        self.msg_edit.textChanged.connect(self._on_message_changed)
        ll.addWidget(self.msg_edit, 1)
        info = QHBoxLayout()
        self.msg_count = muted("", wrap=False)
        self.tag_warn = QLabel("")
        self.tag_warn.setProperty("tone", "warn")
        info.addWidget(self.msg_count)
        info.addStretch(1)
        info.addWidget(self.tag_warn)
        ll.addLayout(info)
        att = QGroupBox("Attachment (optional)")
        al = QVBoxLayout(att)
        arow = QHBoxLayout()
        self.attach_btn = button("Choose file...", info="Images .jpg .jpeg .png, video .mp4, "
                                                        "documents .pdf .docx .xlsx .zip. The "
                                                        "message becomes the caption.")
        self.attach_btn.clicked.connect(self._choose_attachment)
        arow.addWidget(self.attach_btn)
        self.chip = QFrame(objectName="chip")
        cl = QHBoxLayout(self.chip)
        cl.setContentsMargins(10, 4, 6, 4)
        self.chip_text = QLabel()
        self.chip_rm = button("✕", "chip", "Remove the attachment.")
        self.chip_rm.clicked.connect(self._remove_attachment)
        cl.addWidget(self.chip_text)
        cl.addWidget(self.chip_rm)
        arow.addWidget(self.chip)
        arow.addStretch(1)
        al.addLayout(arow)
        self.thumb = QLabel()
        self.thumb.setVisible(False)
        al.addWidget(self.thumb)
        ll.addWidget(att)
        self.chip.setVisible(False)
        split.addWidget(left)
        right = QFrame(objectName="previewPane")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(16, 14, 16, 14)
        rl.addWidget(QLabel("<b>Live preview</b>"))
        self.preview_combo = tip(QComboBox(), "Pick a recipient to see their exact message.")
        self.preview_combo.currentIndexChanged.connect(self._update_preview)
        rl.addWidget(self.preview_combo)
        self.bubble = QLabel(objectName="bubble")
        self.bubble.setWordWrap(True)
        self.bubble.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.bubble.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.bubble.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 6, 0, 0)
        hl.addWidget(self.bubble, alignment=Qt.AlignmentFlag.AlignRight)
        hl.addStretch(1)
        sc.setWidget(holder)
        sc.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        rl.addWidget(sc, 1)
        split.addWidget(right)
        split.setSizes([640, 420])
        lay.addWidget(split)
        return w

    def _emoji_menu(self) -> QMenu:
        menu = QMenu(self)
        holder = QWidget()
        grid = QGridLayout(holder)
        grid.setSpacing(2)
        for i, emo in enumerate(EMOJIS):
            b = QToolButton()
            b.setText(emo)
            b.setProperty("kind", "emoji")
            b.setAutoRaise(True)
            b.clicked.connect(lambda _=False, e=emo: (self._insert_text(e), menu.close()))
            grid.addWidget(b, i // 10, i % 10)
        act = QWidgetAction(menu)
        act.setDefaultWidget(holder)
        menu.addAction(act)
        return menu

    # ------------------------------------------------------------------ dispatch tab
    def _build_dispatch_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(10)
        top = QHBoxLayout()
        chg = QGroupBox("Send by")
        cgl = QVBoxLayout(chg)
        self.r_wa = tip(QRadioButton("WhatsApp"), "Send the WhatsApp message to everyone with "
                                                  "a valid phone number.")
        self.r_em = tip(QRadioButton("Email"), "Send the email to everyone with a valid email "
                                               "address, one by one.")
        self.r_wa.setChecked(True)
        grp = QButtonGroup(self)
        grp.addButton(self.r_wa)
        grp.addButton(self.r_em)
        cgl.addWidget(self.r_wa)
        cgl.addWidget(self.r_em)
        self.r_wa.toggled.connect(self._channel_changed)
        top.addWidget(chg, 1)

        thr = QGroupBox("Pace for this channel")
        fl = QGridLayout(thr)
        self.sp_dmin = tip(QSpinBox(), "Shortest random wait between two messages.")
        self.sp_dmax = tip(QSpinBox(), "Longest random wait between two messages.")
        self.sp_hour = tip(QSpinBox(), "Email only: never send more than this many per hour.")
        for sp in (self.sp_dmin, self.sp_dmax):
            sp.setRange(1, 3600)
            sp.setSuffix(" s")
        self.sp_hour.setRange(0, 5000)
        self.sp_hour.setSpecialValueText("No limit")
        self.sp_hour.setSuffix(" per hour")
        fl.addWidget(QLabel("Random delay"), 0, 0)
        fl.addWidget(self.sp_dmin, 0, 1)
        fl.addWidget(QLabel("to"), 0, 2)
        fl.addWidget(self.sp_dmax, 0, 3)
        self.l_hour = QLabel("At most")
        fl.addWidget(self.l_hour, 1, 0)
        fl.addWidget(self.sp_hour, 1, 1)
        more = button("More pace options...", info="Batch breaks, timeouts and more in "
                                                     "Preferences.")
        more.clicked.connect(lambda: self.show_prefs("WhatsApp" if self.r_wa.isChecked() else "Email"))
        fl.addWidget(more, 1, 3)
        self.estimate = muted("")
        fl.addWidget(self.estimate, 2, 0, 1, 4)
        for sp in (self.sp_dmin, self.sp_dmax, self.sp_hour):
            sp.valueChanged.connect(self._throttle_changed)
        top.addWidget(thr, 3)

        ctl = QGroupBox("Controls")
        cl = QVBoxLayout(ctl)
        brow = QHBoxLayout()
        self.start_btn = button("Start", "primary", "Check everything and start sending.")
        self.pause_btn = button("Pause", info="Pause after the current message. Click again to "
                                              "resume.")
        self.stop_btn = button("Stop", "danger", "End the run. Unsent recipients are marked "
                                                 "Skipped.")
        self.start_btn.clicked.connect(self._start_dispatch)
        self.pause_btn.clicked.connect(self._pause_resume)
        self.stop_btn.clicked.connect(self._stop_dispatch)
        for b in (self.start_btn, self.pause_btn, self.stop_btn):
            brow.addWidget(b)
        cl.addLayout(brow)
        self.export_btn = button("Export delivery report (CSV)...",
                                 info="Save the run's results: time, recipient, status, "
                                      "detail and the exact message or subject.")
        self.export_btn.clicked.connect(self._export_report)
        cl.addWidget(self.export_btn)
        self.run_label = muted("Idle")
        cl.addWidget(self.run_label)
        top.addWidget(ctl, 2)
        lay.addLayout(top)

        stats = QHBoxLayout()
        self.stat_labels = {}
        for key, label, tone in (("sent", "Sent", "ok"), ("failed", "Failed", "err"),
                                 ("skipped", "Skipped", "warn"), ("pending", "Pending", "info")):
            f = QFrame()
            f.setProperty("stat", True)
            fl2 = QVBoxLayout(f)
            fl2.setContentsMargins(14, 8, 14, 8)
            v = QLabel("0")
            v.setProperty("role", "statValue")
            v.setProperty("tone", tone)
            lab = QLabel(label)
            lab.setProperty("role", "statLabel")
            fl2.addWidget(v)
            fl2.addWidget(lab)
            self.stat_labels[key] = v
            stats.addWidget(f)
        lay.addLayout(stats)
        prow = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setFormat("%v / %m")
        self.countdown = muted("", wrap=False)
        self.countdown.setMinimumWidth(220)
        prow.addWidget(self.progress, 1)
        prow.addWidget(self.countdown)
        lay.addLayout(prow)
        split = QSplitter(Qt.Orientation.Vertical)
        self.del_table = QTableWidget(0, 6)
        self.del_table.setHorizontalHeaderLabels(["#", "Time", "Recipient", "Name", "Status", "Detail"])
        self.del_table.verticalHeader().setVisible(False)
        self.del_table.setAlternatingRowColors(True)
        self.del_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.del_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for col, wd in ((0, 46), (1, 160), (2, 220), (3, 160), (4, 90)):
            self.del_table.setColumnWidth(col, wd)
        self.del_table.horizontalHeader().setSectionResizeMode(self.D_DETAIL, QHeaderView.ResizeMode.Stretch)
        split.addWidget(self.del_table)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_view.setPlaceholderText("Activity log")
        tip(self.log_view, "What CommMate did and when: connections, each send, pauses and "
                           "errors. The same lines go to the log file.")
        tip(self.del_table, "Live result for every recipient of the current run. The Detail "
                            "column explains failures.")
        split.addWidget(self.log_view)
        split.setSizes([380, 140])
        lay.addWidget(split, 1)
        self._channel_changed()
        self._set_run_buttons(RunState.IDLE)
        return w

    # ================================================================== preferences / theme
    def apply_preferences(self) -> None:
        self.effective_theme = apply_app_style(self.settings)
        ed = QFont(self.settings.get("editor_font_family") or self.font().family())
        ed.setPointSize(int(self.settings.get("editor_font_size")))
        self.msg_edit.setFont(ed)
        self.email_tab.body.setFont(ed)
        self.email_tab.e_subject.setFont(ed)
        infotips.set_enabled(bool(self.settings.get("show_info_icons")))
        self._recolor_rec_rows()
        self._recolor_delivery_rows()
        self._update_footer_dot()
        self._refresh_recipient_table_numbers()
        self.email_tab.refresh_account()
        self._channel_changed()

    def _set_theme(self, mode: str) -> None:
        self.settings.set("theme", mode)
        self.apply_preferences()

    def show_prefs(self, page: str = "") -> None:
        dlg = PreferencesDialog(self.settings, self, self)
        if page and page in dlg.PAGES:
            dlg.nav.setCurrentRow(dlg.PAGES.index(page))
        dlg.applied.connect(self.apply_preferences)
        dlg.exec()

    def _tone(self, key: str) -> QColor:
        return QColor(theme.color(getattr(self, "effective_theme", "light"), key,
                                  self.settings.get("accent")))

    # ================================================================== connection
    def _pair(self) -> None:
        if self.engine.is_running():
            return
        self.qr_label.setText("Starting the browser...\nthis can take a few seconds")
        self.qr_label.setPixmap(QPixmap())
        self.engine.start()

    def _logout(self) -> None:
        if self.queue.busy:
            QMessageBox.information(self, "Dispatch running", "Stop the dispatch first.")
            return
        if QMessageBox.question(self, "Unlink WhatsApp", "Log out of WhatsApp on this PC and "
                                "delete the saved session?\nYou will need to scan the QR code "
                                "again.") != QMessageBox.StandardButton.Yes:
            return
        self.engine.logout()

    def _on_engine_state(self, state: EngineState, info: str) -> None:
        tones = {EngineState.CONNECTED: "ok", EngineState.AWAITING_SCAN: "wait",
                 EngineState.LOADING: "wait", EngineState.STARTING: "wait",
                 EngineState.ERROR: "err", EngineState.DISCONNECTED: "off"}
        text = state.value
        if state == EngineState.CONNECTED:
            text = f"Connected as {self.engine.me}" if self.engine.me else "Connected"
        self.badge.setText(text)
        set_prop(self.badge, "tone", tones.get(state, "off"))
        running = self.engine.is_running() or state in (
            EngineState.STARTING, EngineState.LOADING, EngineState.AWAITING_SCAN, EngineState.CONNECTED)
        self.pair_btn.setEnabled(not running)
        self.logout_btn.setEnabled((running or PAIRED_FLAG.exists()) and not self.queue.busy)
        if state == EngineState.CONNECTED:
            extra = f" Browser: {self.engine.browser_label}; rendering: {self.engine.compute_label}." \
                if self.engine.browser_label else ""
            self.conn_info.setText("Ready to send. The link is saved on this PC." + extra)
            self.qr_label.setPixmap(QPixmap())
            self.qr_label.setText("WhatsApp is connected")
            self.qr_caption.setText(self.engine.me)
        elif state == EngineState.AWAITING_SCAN:
            self.conn_info.setText("Waiting for you to scan the QR code with your phone...")
            self.qr_caption.setText("The code refreshes automatically.")
        elif state in (EngineState.STARTING, EngineState.LOADING):
            self.conn_info.setText(info or "Working...")
            if self.qr_label.pixmap() is None or self.qr_label.pixmap().isNull():
                self.qr_label.setText(info or "Loading...")
        elif state == EngineState.ERROR:
            self.conn_info.setText("Error: " + info)
            self.qr_label.setPixmap(QPixmap())
            self.qr_label.setText("Could not start WhatsApp.\nSee the message on the left.")
            self._log(f"WhatsApp error: {info}")
        else:
            self.conn_info.setText(info or "Not connected.")
            self.qr_label.setPixmap(QPixmap())
            self.qr_label.setText("QR code will appear here")
            self.qr_caption.setText("")
        self.foot_conn.setText("WhatsApp: " + text)
        self._update_footer_dot()
        if info and state != EngineState.ERROR and info != self.engine.me:
            self._log(f"WhatsApp: {text} - {info}")

    def _update_footer_dot(self) -> None:
        key = {EngineState.CONNECTED: "accent", EngineState.ERROR: "danger",
               EngineState.DISCONNECTED: "muted"}.get(self.engine.state, "warn")
        self.foot_dot.setStyleSheet(f"color: {self._tone(key).name()}; font-size: 12pt;")
        a = self.email_account
        self.foot_mail.setText(f"Email: {a.email}" if a.email else "Email: not set up")

    def _on_qr(self, png: bytes) -> None:
        if not png:
            return
        pm = QPixmap()
        if pm.loadFromData(png):
            self.qr_label.setText("")
            self.qr_label.setPixmap(pm.scaled(300, 300, Qt.AspectRatioMode.KeepAspectRatio,
                                              Qt.TransformationMode.FastTransformation))

    # ================================================================== email account
    def configure_email(self) -> None:
        dlg = EmailAccountDialog(self.email_account, self.account_store, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.email_account = dlg.acc
            log.info("Email account saved for %s via %s", dlg.acc.email, dlg.acc.smtp_host)
            self.email_tab.refresh_account()
            self._update_footer_dot()

    def forget_email_secrets(self) -> None:
        self.account_store.forget_secrets()
        self.email_account.password = ""
        self.email_account.ms_refresh_token = ""
        self.email_account.ms_access_token = ""
        QMessageBox.information(self, "Saved sign-ins", "The saved email password and Microsoft "
                                                        "sign-in were deleted from this PC.")

    def _ensure_email_password(self) -> bool:
        a = self.email_account
        if a.auth == "password" and not a.password:
            pw, ok = QInputDialog.getText(self, "Email password",
                                          f"Password or app password for {a.username or a.email}:",
                                          QLineEdit.EchoMode.Password)
            if not ok or not pw:
                return False
            a.password = pw
        return True

    def send_test_email(self) -> None:
        a = self.email_account
        probs = a.problems() + self.email_tab.problems()
        if not a.email:
            probs.insert(0, "Set up your email account first.")
        if probs:
            QMessageBox.warning(self, "Test email", "\n".join("- " + p for p in probs))
            return
        if not self._ensure_email_password():
            return
        rec = dataclasses.replace(self.email_tab.preview_recipient())
        rec.email, rec.email_valid, rec.cc, rec.bcc = a.email, True, "", ""
        tpl = self.email_tab.template()
        tpl.subject = "[TEST] " + tpl.subject

        def work():
            session = EmailSession(a, float(self.settings.get("email_timeout")))
            try:
                msg, rcpts = build_message(a, tpl, rec)
                return session.send(msg, rcpts)
            finally:
                session.close()
        self.email_tab.b_test.setEnabled(False)
        self._log("Sending a test email to " + a.email)
        self._tasks.append(BackgroundTask(work, self._test_done).start())

    def _test_done(self, result, err) -> None:
        self.email_tab.b_test.setEnabled(True)
        if err:
            self._log(f"Test email failed: {err}")
            QMessageBox.warning(self, "Test email", f"The test email was not sent.\n\n{err}")
        else:
            self._log(f"Test email: {result}")
            QMessageBox.information(self, "Test email", f"Test email sent to "
                                    f"{self.email_account.email}. Check your inbox (and spam "
                                    "folder).")

    # ================================================================== recipients
    def known_tags(self) -> set[str]:
        return available_tags(self.recipients)

    def _region(self) -> str:
        return self.region_combo.currentData() or "IN"

    def _region_changed(self) -> None:
        self.settings.set("default_region", self._region())
        if self.recipients:
            self.recipients = [revalidate(r, self._region()) for r in self.recipients]
            self._reload_rec_table()
        self._live_validate()

    def _live_validate(self) -> None:
        r = make_recipient(self.in_phone.text(), region=self._region(), email=self.in_email.text())
        parts = []
        if self.in_phone.text().strip():
            parts.append(f"WhatsApp: {r.pretty()}" if r.valid else f"Phone: {r.error}")
        if self.in_email.text().strip():
            parts.append(f"Email: {r.email}" if r.email_valid else f"Email: {r.email_error}")
        set_prop(self.in_phone, "invalid", bool(self.in_phone.text().strip()) and not r.valid)
        set_prop(self.in_email, "invalid", bool(self.in_email.text().strip()) and not r.email_valid)
        self.phone_hint.setText("   ".join(parts))

    def _add_manual(self) -> None:
        if not self.in_phone.text().strip() and not self.in_email.text().strip():
            self.in_phone.setFocus()
            return
        r = make_recipient(self.in_phone.text(), self.in_name.text(), self.in_v1.text(),
                           self.in_v2.text(), self._region(), email=self.in_email.text())
        if not r.valid and not r.email_valid:
            if QMessageBox.question(self, "Invalid", "Neither the phone number nor the email "
                                    "address is valid. Add anyway? It will be skipped when "
                                    "sending.") != QMessageBox.StandardButton.Yes:
                return
        self.recipients.append(r)
        self._append_rec_row(len(self.recipients) - 1)
        for e in (self.in_phone, self.in_email, self.in_name, self.in_v1, self.in_v2):
            e.clear()
        self.in_phone.setFocus()
        self._recipients_changed()

    def _import_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import recipients",
                                              str(self.settings.folder("import_dir")),
                                              "Spreadsheets (*.csv *.xlsx);;All files (*)")
        if not path:
            return
        self.rec_summary.setText(f"Reading {Path(path).name}...")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self._tasks.append(BackgroundTask(load_recipients, lambda res, err: self._import_done(
            path, res, err), path, self._region()).start())

    def _import_done(self, path, res, err) -> None:
        QApplication.restoreOverrideCursor()
        if err is not None:
            self._refresh_recipient_summary()
            QMessageBox.critical(self, "Import failed", f"Could not read the file:\n{err}")
            return
        recs, warnings = res
        if self.recipients:
            box = QMessageBox(self)
            box.setWindowTitle("Import")
            box.setText(f"{len(recs)} rows found. Add them to the {len(self.recipients)} "
                        "existing recipients or replace the list?")
            add = box.addButton("Add", QMessageBox.ButtonRole.AcceptRole)
            rep = box.addButton("Replace", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() == rep:
                self.recipients = []
            elif box.clickedButton() != add:
                return
        self.recipients.extend(recs)
        self._reload_rec_table()
        wa = sum(r.valid for r in recs)
        em = sum(r.email_valid for r in recs)
        msg = (f"Imported {len(recs)} rows from {Path(path).name}: {wa} with a WhatsApp "
               f"number, {em} with an email address.")
        extra = sorted({k for r in recs for k in r.fields})
        if extra:
            msg += " Extra tags: " + ", ".join("{" + k + "}" for k in extra[:12])
        self._log(msg)
        QMessageBox.information(self, "Import complete", "\n".join([msg] + warnings))

    def _paste_numbers(self) -> None:
        text, ok = QInputDialog.getMultiLineText(
            self, "Paste recipients", "One person per line: phone or email, name, var1, var2 "
                                      "(comma or tab separated)")
        if not ok or not text.strip():
            return
        added = 0
        for line in text.splitlines()[:100000]:
            if not line.strip():
                continue
            parts = [p.strip() for p in (line.split("\t") if "\t" in line else line.split(","))]
            parts += [""] * (4 - len(parts))
            first = parts[0]
            if "@" in first:
                r = make_recipient("", parts[1], parts[2], parts[3], self._region(),
                                   "paste", email=first)
            else:
                r = make_recipient(first, parts[1], parts[2], parts[3], self._region(), "paste")
            self.recipients.append(r)
            added += 1
        self._reload_rec_table()
        self._log(f"Pasted {added} recipients.")

    def _save_sample(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save sample template",
                                              str(self.settings.folder("import_dir") /
                                                  "recipients_template.csv"), "CSV (*.csv)")
        if path:
            write_sample_csv(path)
            self._log(f"Sample template saved to {path}")

    def _remove_selected(self) -> None:
        rows = sorted({i.row() for i in self.rec_table.selectedIndexes()}, reverse=True)
        for r in rows:
            del self.recipients[r]
        if rows:
            self._reload_rec_table()

    def _remove_invalid(self) -> None:
        before = len(self.recipients)
        self.recipients = [r for r in self.recipients if r.valid or r.email_valid]
        if len(self.recipients) != before:
            self._reload_rec_table()
            self._log(f"Removed {before - len(self.recipients)} invalid recipients.")

    def _clear_recipients(self) -> None:
        if self.recipients and QMessageBox.question(
                self, "Clear all", f"Remove all {len(self.recipients)} recipients?"
        ) == QMessageBox.StandardButton.Yes:
            self.recipients = []
            self._reload_rec_table()

    def _reload_rec_table(self) -> None:
        self._updating_table = True
        self.rec_table.setUpdatesEnabled(False)
        self.rec_table.setRowCount(0)
        self.rec_table.setRowCount(len(self.recipients))
        for i in range(len(self.recipients)):
            self._fill_rec_row(i)
        self.rec_table.setUpdatesEnabled(True)
        self._updating_table = False
        self._recipients_changed()

    def _refresh_recipient_table_numbers(self) -> None:
        if hasattr(self, "rec_table") and self.recipients:
            self._reload_rec_table()

    def _append_rec_row(self, i: int) -> None:
        self._updating_table = True
        self.rec_table.insertRow(i)
        self._fill_rec_row(i)
        self._updating_table = False
        self.rec_table.scrollToBottom()

    def _wa_display(self, r: Recipient) -> str:
        if not r.valid:
            return "-"
        return r.e164 if self.settings.get("phone_display") == "e164" else r.pretty()

    def _fill_rec_row(self, i: int) -> None:
        r = self.recipients[i]
        more = "; ".join(f"{k}={v}" for k, v in list(r.fields.items())[:8] if v)
        if r.attachment:
            more = (f"attachment={r.attachment}; " + more).strip("; ")
        values = [str(i + 1), r.raw, self._wa_display(r), r.email, r.name, r.var1, r.var2, more,
                  "Valid" if r.valid else (r.error if r.raw else "-"),
                  "Valid" if r.email_valid else (r.email_error if r.email else "-")]
        editable = {self.COL_PHONE, self.COL_EMAIL, self.COL_NAME, self.COL_V1, self.COL_V2}
        for c, v in enumerate(values):
            it = QTableWidgetItem(v)
            if c not in editable:
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.rec_table.setItem(i, c, it)
        self._color_rec_row(i)

    def _color_rec_row(self, i: int) -> None:
        r = self.recipients[i]
        bg = QColor(0, 0, 0, 0) if (r.valid or r.email_valid) else self._tone("invalid_row")
        for c in range(self.rec_table.columnCount()):
            it = self.rec_table.item(i, c)
            if it:
                it.setBackground(bg)
        for col, ok, present in ((self.COL_WAOK, r.valid, bool(r.raw)),
                                 (self.COL_EMOK, r.email_valid, bool(r.email))):
            it = self.rec_table.item(i, col)
            if it:
                it.setForeground(self._tone("accent" if ok else ("danger" if present else "muted")))

    def _recolor_rec_rows(self) -> None:
        if hasattr(self, "rec_table"):
            for i in range(min(len(self.recipients), self.rec_table.rowCount())):
                self._color_rec_row(i)

    def _rec_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating_table:
            return
        i, c = item.row(), item.column()
        if i >= len(self.recipients):
            return
        r = self.recipients[i]
        val = item.text().strip()
        if c == self.COL_PHONE:
            r.raw = val
        elif c == self.COL_EMAIL:
            r.email = val
        elif c == self.COL_NAME:
            r.name = val
        elif c == self.COL_V1:
            r.var1 = val
        elif c == self.COL_V2:
            r.var2 = val
        self.recipients[i] = revalidate(r, self._region())
        self._updating_table = True
        self._fill_rec_row(i)
        self._updating_table = False
        self._recipients_changed()

    def _recipients_changed(self) -> None:
        self._refresh_recipient_summary()
        self._refresh_preview_combo()
        self.email_tab.refresh_recipients()
        self._update_estimate()

    def _refresh_recipient_summary(self) -> None:
        total = len(self.recipients)
        wa = sum(r.valid for r in self.recipients)
        em = sum(r.email_valid for r in self.recipients)
        none = sum(not (r.valid or r.email_valid) for r in self.recipients)
        self.rec_summary.setText(f"{total} loaded · {wa} with WhatsApp number · {em} with email "
                                 f"· {none} with neither   -   double-click a cell to edit")
        self._refresh_footer_counts()

    # ================================================================== whatsapp composer
    def _insert_text(self, text: str) -> None:
        self.msg_edit.insertPlainText(text)
        self.msg_edit.setFocus()

    def _on_message_changed(self) -> None:
        t = self.msg_edit.toPlainText()
        self.msg_count.setText(f"{len(t)} characters · {t.count(chr(10)) + 1 if t else 0} lines")
        unk = unknown_tags(t, self.known_tags())
        self.tag_warn.setText("Unknown tag: " + ", ".join("{" + u + "}" for u in unk) if unk else "")
        self._update_preview()

    def _refresh_preview_combo(self) -> None:
        cur = self.preview_combo.currentIndex()
        self.preview_combo.blockSignals(True)
        self.preview_combo.clear()
        if not self.recipients:
            self.preview_combo.addItem("Sample recipient (no recipients loaded)", -1)
        for i, r in enumerate(self.recipients[:500]):
            self.preview_combo.addItem(f"{i + 1}. {r.name or '(no name)'} - {r.pretty() or '-'}", i)
        self.preview_combo.setCurrentIndex(cur if 0 <= cur < self.preview_combo.count() else 0)
        self.preview_combo.blockSignals(False)
        self._update_preview()

    def _update_preview(self) -> None:
        if not hasattr(self, "bubble"):
            return
        idx = self.preview_combo.currentData()
        if idx is None or idx < 0 or idx >= len(self.recipients):
            rec = Recipient(raw="+919876543210", name="Asha", var1="Room 12", var2="Monday",
                            e164="+919876543210", valid=True)
        else:
            rec = self.recipients[idx]
        text = render_message(self.msg_edit.toPlainText(), rec)
        parts = []
        if self.attachment:
            parts.append(f"<b>[{htmlmod.escape(Path(self.attachment).name)}]</b>")
        parts.append(htmlmod.escape(text).replace("\n", "<br>") if text else "<i>(empty message)</i>")
        parts.append(f"<div align='right'><small>{datetime.now():%H:%M}</small></div>")
        self.bubble.setText("<br>".join(parts))
        self.bubble.setMaximumWidth(380)

    def _choose_attachment(self) -> None:
        pats = " ".join(f"*{e}" for e in sorted(SUPPORTED_EXT))
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose attachment", str(self.settings.folder("attachments_dir")),
            f"Supported files ({pats});;Images (*.jpg *.jpeg *.png);;Video (*.mp4);;"
            "Documents (*.pdf *.docx *.xlsx *.zip)")
        if not path:
            return
        p = Path(path)
        if p.suffix.lower() not in SUPPORTED_EXT:
            QMessageBox.warning(self, "Unsupported file", f"{p.suffix} files are not supported.")
            return
        size = p.stat().st_size
        if p.suffix.lower() in MEDIA_EXT and size > 64 * 1024 * 1024:
            QMessageBox.warning(self, "Large file", f"{p.name} is {human_size(size)}. WhatsApp "
                                "may refuse media this large.")
        self.attachment = str(p)
        self.chip_text.setText(f"{p.name}  ·  {human_size(size)}")
        self.chip.setVisible(True)
        if p.suffix.lower() in {".jpg", ".jpeg", ".png"}:
            pm = QPixmap(str(p))
            if not pm.isNull():
                self.thumb.setPixmap(pm.scaled(220, 140, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))
                self.thumb.setVisible(True)
        else:
            self.thumb.setVisible(False)
        self._update_preview()

    def _remove_attachment(self) -> None:
        self.attachment = None
        self.chip.setVisible(False)
        self.thumb.setVisible(False)
        self.thumb.clear()
        self._update_preview()

    # ================================================================== dispatch
    def _channel_is_email(self) -> bool:
        return hasattr(self, "r_em") and self.r_em.isChecked()

    def _channel_changed(self, *_):
        if not hasattr(self, "sp_dmin"):
            return
        email = self._channel_is_email()
        p = "email_" if email else ""
        for sp, key in ((self.sp_dmin, p + "delay_min"), (self.sp_dmax, p + "delay_max")):
            sp.blockSignals(True)
            sp.setValue(int(self.settings.get(key)))
            sp.blockSignals(False)
        self.sp_hour.blockSignals(True)
        self.sp_hour.setValue(int(self.settings.get("email_per_hour")))
        self.sp_hour.blockSignals(False)
        set_shown(self.sp_hour, email)
        self.l_hour.setVisible(email)
        self._update_estimate()

    def _throttle_changed(self) -> None:
        if self.sp_dmax.value() < self.sp_dmin.value():
            self.sp_dmax.setValue(self.sp_dmin.value())
        p = "email_" if self._channel_is_email() else ""
        self.settings.set(p + "delay_min", self.sp_dmin.value(), save=False)
        self.settings.set(p + "delay_max", self.sp_dmax.value(), save=False)
        if p:
            self.settings.set("email_per_hour", self.sp_hour.value(), save=False)
        self.settings.save()
        self._update_estimate()

    def _targets(self) -> int:
        if self._channel_is_email():
            return len({r.email.lower() for r in self.recipients if r.email_valid})
        return len({r.e164 for r in self.recipients if r.valid})

    def _estimate_seconds(self, n: int) -> float:
        if n <= 0:
            return 0
        s = self.settings
        p = "email_" if self._channel_is_email() else ""
        avg = (s.get(p + "delay_min") + s.get(p + "delay_max")) / 2
        per = 3 if p else (12 if not self.attachment else 25)
        batch = int(s.get(p + "batch_size") or 0)
        breaks = ((n - 1) // batch) if batch else 0
        brk = (s.get(p + "batch_break_min") + s.get(p + "batch_break_max")) / 2
        total = n * per + (n - 1) * avg + breaks * brk
        cap = int(s.get("email_per_hour") or 0) if p else 0
        if cap:
            total = max(total, (n - 1) // cap * 3600)
        return total

    def _update_estimate(self) -> None:
        if not hasattr(self, "estimate"):
            return
        n = self._targets()
        what = "email address" if self._channel_is_email() else "WhatsApp number"
        if n:
            self.estimate.setText(f"{n} recipients with a valid {what}. Estimated time: about "
                                  f"{fmt_duration(self._estimate_seconds(n))}. Slower is safer.")
        else:
            self.estimate.setText(f"No recipients with a valid {what} yet.")

    def _start_dispatch(self) -> None:
        email = self._channel_is_email()
        problems = []
        if email:
            a = self.email_account
            if not a.email:
                problems.append("Set up the email account first (Email tab).")
            problems += a.problems() if a.email else []
            problems += self.email_tab.problems()
        else:
            if not self.engine.connected:
                problems.append("WhatsApp is not connected (Connection tab).")
            t = self.msg_edit.toPlainText()
            if not t.strip() and not self.attachment:
                problems.append("The WhatsApp message is empty and no file is attached.")
            if self.attachment and not Path(self.attachment).is_file():
                problems.append("The attached file no longer exists.")
            unk = unknown_tags(t, self.known_tags())
            if unk:
                problems.append("Unknown merge tags: " + ", ".join("{" + u + "}" for u in unk))
        n = self._targets()
        if not n:
            problems.append("No recipients with a valid " +
                            ("email address." if email else "WhatsApp number."))
        if problems:
            QMessageBox.warning(self, "Cannot start", "\n".join("- " + p for p in problems))
            return
        if email and not self._ensure_email_password():
            return
        sender = self.email_account.email if email else (self.engine.me or "your WhatsApp")
        if self.settings.get("confirm_before_send"):
            if QMessageBox.question(
                    self, "Start sending",
                    f"Send {'emails' if email else 'WhatsApp messages'} to {n} recipient"
                    f"{'s' if n != 1 else ''} from {sender}, one at a time?\nEstimated time: "
                    f"about {fmt_duration(self._estimate_seconds(n))}.\n\nKeep CommMate open and "
                    "the PC awake until it finishes.") != QMessageBox.StandardButton.Yes:
                return
        if email:
            channel = EmailChannel(self.email_account, self.email_tab.template(),
                                   float(self.settings.get("email_timeout")))
            if not self.settings.get("email_save_to_sent"):
                channel.account = dataclasses.replace(self.email_account, imap_enabled=False)
        else:
            channel = WhatsAppChannel(self.engine, self.msg_edit.toPlainText(), self.attachment)
        self.del_table.setRowCount(0)
        self.del_table.setRowCount(len(self.recipients))
        for i, r in enumerate(self.recipients):
            for c, v in enumerate([str(i + 1), "", channel.address(r) or "-", r.name, "Pending", ""]):
                self.del_table.setItem(i, c, QTableWidgetItem(v))
        self.progress.setMaximum(max(1, len(self.recipients)))
        self.progress.setValue(0)
        self._log(f"{channel.name} dispatch started: {len(self.recipients)} rows.")
        self.queue.start(channel, list(self.recipients))
        self.tabs.setCurrentIndex(4)

    def _pause_resume(self) -> None:
        if self.queue.state == RunState.RUNNING:
            self.queue.pause()
        elif self.queue.state == RunState.PAUSED:
            self.queue.resume()

    def _stop_dispatch(self) -> None:
        if QMessageBox.question(self, "Stop", "Stop sending? Recipients not yet reached are "
                                "marked as skipped.") == QMessageBox.StandardButton.Yes:
            self.queue.stop()

    def _set_run_buttons(self, state: RunState) -> None:
        busy = state in (RunState.RUNNING, RunState.PAUSED, RunState.STOPPING)
        self.start_btn.setEnabled(not busy)
        self.pause_btn.setEnabled(state in (RunState.RUNNING, RunState.PAUSED))
        self.pause_btn.setText("Resume" if state == RunState.PAUSED else "Pause")
        self.stop_btn.setEnabled(state in (RunState.RUNNING, RunState.PAUSED))
        has_jobs = bool(self.queue.jobs)
        self.export_btn.setEnabled(has_jobs and (not busy or state == RunState.PAUSED))
        for wdg in (self.add_btn, self.attach_btn, self.chip_rm, self.r_wa, self.r_em,
                    self.email_tab.b_account):
            wdg.setEnabled(not busy)
        self.logout_btn.setEnabled(not busy and (self.engine.is_running() or PAIRED_FLAG.exists()))
        self.msg_edit.setReadOnly(busy)
        self.email_tab.body.setReadOnly(busy)
        self.email_tab.e_subject.setReadOnly(busy)

    def _on_run_state(self, state: RunState, info: str) -> None:
        self._set_run_buttons(state)
        self.run_label.setText(state.value + (f" - {info}" if info else ""))
        if state == RunState.PAUSED and info and "user" not in info.lower():
            self.tabs.setCurrentIndex(4)
            QApplication.alert(self)
        if state == RunState.FINISHED:
            self.countdown.setText("")
            self._log(f"Dispatch finished: {info}")
            if self.settings.get("auto_save_report"):
                try:
                    path = self.settings.folder("reports_dir") / self._report_name()
                    path.parent.mkdir(parents=True, exist_ok=True)
                    self.queue.export_report(path)
                    self._log(f"Report saved: {path}")
                except OSError as exc:
                    self._log(f"Could not save the report: {exc}")
            if self.settings.get("sound_on_finish"):
                QApplication.beep()
            QApplication.alert(self)

    def _report_name(self) -> str:
        import re as _re
        now = datetime.now()
        ch = self.queue.channel.name.lower() if self.queue.channel else "run"
        name = (self.settings.get("report_name_pattern") or "{channel}_report_{date}_{time}")
        name = name.replace("{channel}", ch).replace("{date}", f"{now:%Y%m%d}").replace(
            "{time}", f"{now:%H%M%S}")
        name = _re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .") or "report"
        return name[:120] + ".csv"

    def _on_job(self, index: int, status: str, detail: str, ts: str) -> None:
        row = index - 1
        if row >= self.del_table.rowCount():
            return
        for c, v in ((self.D_TIME, ts), (self.D_STATUS, status), (self.D_DETAIL, detail)):
            it = self.del_table.item(row, c)
            if it is None:
                it = QTableWidgetItem()
                self.del_table.setItem(row, c, it)
            it.setText(v)
        self._color_delivery_row(row)
        if status == JobStatus.SENDING.value:
            self.del_table.scrollToItem(self.del_table.item(row, 0),
                                        QAbstractItemView.ScrollHint.PositionAtCenter)

    def _color_delivery_row(self, row: int) -> None:
        it = self.del_table.item(row, self.D_STATUS)
        if not it:
            return
        key = {"Sent": "accent", "Failed": "danger", "Skipped": "warn",
               "Sending": "info"}.get(it.text(), "muted")
        it.setForeground(self._tone(key))
        f = it.font()
        f.setBold(True)
        it.setFont(f)

    def _recolor_delivery_rows(self) -> None:
        if hasattr(self, "del_table"):
            for r in range(self.del_table.rowCount()):
                self._color_delivery_row(r)

    def _on_progress(self, c: Counts) -> None:
        self.stat_labels["sent"].setText(str(c.sent))
        self.stat_labels["failed"].setText(str(c.failed))
        self.stat_labels["skipped"].setText(str(c.skipped))
        self.stat_labels["pending"].setText(str(c.pending))
        if c.total:
            self.progress.setMaximum(c.total)
            self.progress.setValue(c.done)
        self._last_counts = c
        self._refresh_footer_counts()

    def _refresh_footer_counts(self) -> None:
        c = self._last_counts
        if c and c.total:
            self.foot_counts.setText(f"Sent: {c.sent}   Failed: {c.failed}   "
                                     f"Skipped: {c.skipped}   Pending: {c.pending}")
        else:
            self.foot_counts.setText(f"Recipients: {len(self.recipients)}")

    def _on_wait(self, seconds: int, reason: str) -> None:
        self.countdown.setText(f"{reason} {fmt_duration(seconds)}" if seconds else "")

    def _export_report(self) -> None:
        if not self.queue.jobs:
            QMessageBox.information(self, "No report", "Run a dispatch first.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export delivery report",
                                              str(self.settings.folder("reports_dir") /
                                                  self._report_name()), "CSV (*.csv)")
        if path:
            try:
                self.queue.export_report(path)
                self._log(f"Report exported: {path}")
            except OSError as exc:
                QMessageBox.warning(self, "Export", f"Could not save the report:\n{exc}")

    # ================================================================== help / about / updates
    def show_help(self, section: str = "") -> None:
        if self._help is None:
            self._help = HelpDialog(self)
        self._help.show_section(section)
        self._help.show()
        self._help.raise_()
        self._help.activateWindow()

    def show_terms(self) -> None:
        TermsSplash(self.logo, dark=self.effective_theme == "dark", view_only=True,
                    parent=self).exec()

    def show_credits(self) -> None:
        CreditsSplash(self.logo, dark=self.effective_theme == "dark", parent=self).exec()

    def show_about(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle(f"About {APP_NAME}")
        dlg.setMinimumWidth(520)
        lay = QVBoxLayout(dlg)
        top = QHBoxLayout()
        lg = QLabel()
        lg.setPixmap(circular_logo(self.logo, 84))
        top.addWidget(lg)
        built = f" · built {BUILD_DATE}" if BUILD_DATE else ""
        info = QLabel(f"<h2 style='margin:0'>{APP_NAME}</h2>Version {APP_VERSION}{built}<br>"
                      f"Developed by <b>{AUTHOR}</b> ({AUTHOR_CALLSIGN})<br>"
                      f"Contact: <a href='mailto:{CONTACT_EMAIL}'>{CONTACT_EMAIL}</a>")
        info.setOpenExternalLinks(True)
        info.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        top.addWidget(info, 1)
        lay.addLayout(top)
        lay.addWidget(muted("Personalised WhatsApp messages and emails for personal use. Not "
                            "affiliated with WhatsApp, Meta, Google or Microsoft."))
        cr = QTextBrowser()
        cr.setHtml("<b>Built with</b><br>" + "<br>".join(
            f"{htmlmod.escape(c)} - {htmlmod.escape(w)} ({htmlmod.escape(lic)})"
            for c, w, _x, lic in CREDITS) + f"<br><br><i>{htmlmod.escape(NO_MODELS_NOTE)}</i>")
        cr.setMinimumHeight(220)
        lay.addWidget(cr)
        row = QHBoxLayout()
        copy_btn = button("Copy email address", info="Copy the contact address to the clipboard.")
        copy_btn.clicked.connect(lambda: QGuiApplication.clipboard().setText(CONTACT_EMAIL))
        close = button("Close", "primary")
        close.clicked.connect(dlg.accept)
        row.addWidget(copy_btn)
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)
        attach_info_icons(dlg)
        dlg.exec()

    def check_updates_manual(self) -> None:
        self._log("Checking for updates...")
        self._tasks.append(BackgroundTask(updater.check, lambda r, e: self._update_result(r, e, True)).start())

    def check_updates_quiet(self) -> None:
        self._tasks.append(BackgroundTask(updater.check, lambda r, e: self._update_result(r, e, False)).start())

    def _update_result(self, res, err, loud: bool) -> None:
        self.settings.set("last_update_check", self.settings.fmt_time(datetime.now()))
        if err:
            self._log(f"Update check: {err}")
            if loud:
                QMessageBox.information(self, "Updates", f"Could not check for updates.\n{err}")
            return
        if res["newer"]:
            box = QMessageBox(self)
            box.setWindowTitle("Update available")
            box.setText(f"{APP_NAME} {res['latest']} is available (you have {APP_VERSION}).")
            box.setDetailedText(res["notes"] or "No release notes.")
            open_b = box.addButton("Open download page", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() == open_b:
                QDesktopServices.openUrl(QUrl(res["url"]))
        elif loud:
            QMessageBox.information(self, "Updates", f"You have the latest version ({APP_VERSION}).")
        self._log(f"Update check: latest is {res['latest'] or 'unknown'}")

    # ================================================================== misc
    def open_path(self, path: Path) -> None:
        path = Path(path)
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _on_tab_changed(self, idx: int) -> None:
        self.settings.set("last_tab", idx)
        if idx == 2:
            self._update_preview()
        if idx == 3:
            self.email_tab.update_preview()
        if idx == 4:
            self._update_estimate()

    def _log(self, msg: str) -> None:
        self.log_view.appendPlainText(f"[{self.settings.fmt_time(datetime.now())}] {msg}")
        log.info(msg)

    def _auto_lock_tick(self) -> None:
        minutes = int(self.settings.get("auto_lock_minutes") or 0)
        if minutes and not self.queue.busy and self.isVisible() and \
                time.monotonic() - self.idle.last > minutes * 60:
            self._log("Locked after inactivity.")
            self.lock_app()

    def lock_app(self) -> None:
        app = QApplication.instance()
        app.setQuitOnLastWindowClosed(False)
        self.hide()
        if self._help:
            self._help.hide()
        accepted = LoginDialog(self.auth, self.logo).exec() == QDialog.DialogCode.Accepted
        app.setQuitOnLastWindowClosed(True)
        self.idle.last = time.monotonic()
        if accepted:
            self.show()
        else:
            self._force_close = True
            self.close()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.queue.busy and not getattr(self, "_force_close", False):
            if QMessageBox.question(self, "Quit", "A dispatch is running. Stop it and quit?"
                                    ) != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        if self.queue.busy:
            self.queue.stop()
            self.queue.join(5)
        self.settings.save()
        self.engine.shutdown()
        event.accept()


# ============================================================================ bootstrap
class _RedactingFilter(logging.Filter):
    """Belt and braces: never let anything that looks like a secret into the log."""
    import re as _re
    PAT = _re.compile(r"(?i)(password|passwd|pwd|token|secret|authorization)(\W{0,3})[^\s,;]+")

    def filter(self, record):
        try:
            msg = record.getMessage()
        except (TypeError, ValueError):
            return True
        red = self.PAT.sub(r"\1\2***", msg)
        if red != msg:
            record.msg, record.args = red, ()
        return True


def setup_logging(level: str = "INFO") -> None:
    handler = logging.handlers.RotatingFileHandler(LOG_DIR / "app.log", maxBytes=2_000_000,
                                                   backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(_RedactingFilter())
    root = logging.getLogger()
    root.setLevel(getattr(logging, level, logging.INFO))
    root.addHandler(handler)
    if not getattr(sys, "frozen", False):
        root.addHandler(logging.StreamHandler())


def install_excepthook() -> None:
    def hook(etype, value, tb):
        logging.getLogger("crash").error("".join(traceback.format_exception(etype, value, tb)))
        try:
            QMessageBox.critical(None, "Unexpected error",
                                 f"{value}\n\nDetails were written to {LOG_DIR / 'app.log'}")
        except RuntimeError:
            pass
    sys.excepthook = hook


def main() -> int:
    settings = Settings()
    setup_logging(settings.get("log_level"))
    install_excepthook()
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"VU3INI.{APP_ID}")
        except (AttributeError, OSError):
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(AUTHOR)
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)
    idle = IdleWatcher()
    app.installEventFilter(idle)

    lock = QLockFile(str(DATA_DIR / "app.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None, APP_NAME, f"{APP_NAME} is already running.")
        return 0
    copied = migrate_from_wamultisender()
    if copied:
        settings.load()
        log.info("Imported from WhatsApp Multi-Sender: %s", ", ".join(copied))
    mode = apply_app_style(settings)
    logo = load_logo()
    if not logo.isNull():
        app.setWindowIcon(QIcon(logo))

    if settings.get("show_credits_splash"):
        CreditsSplash(logo, dark=(mode == "dark")).exec()
    if TermsSplash(logo, dark=(mode == "dark")).exec() != QDialog.DialogCode.Accepted:
        return 0
    auth = AuthManager()
    if LoginDialog(auth, logo).exec() != QDialog.DialogCode.Accepted:
        return 0
    win = MainWindow(settings, auth, logo, idle)
    win.show()
    if copied:
        win._log("Settings and WhatsApp link imported from WhatsApp Multi-Sender Utility.")
    if settings.get("check_updates_on_start"):
        QTimer.singleShot(3000, win.check_updates_quiet)
    app.setQuitOnLastWindowClosed(True)
    code = app.exec()
    lock.unlock()
    return code


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--self-test":
        import selftest
        out = sys.argv[2] if len(sys.argv) >= 3 else str(Path.cwd() / "commmate-selftest.json")
        sys.exit(selftest.run(out))
    sys.exit(main())
