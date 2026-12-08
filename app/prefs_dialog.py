"""prefs_dialog.py - Preferences window: every customisable option in one place."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFontComboBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton,
                               QRadioButton, QScrollArea, QSpinBox, QStackedWidget,
                               QVBoxLayout, QWidget)

import phonenumbers
from config import (DATA_DIR, DEFAULT_SETTINGS, IS_PORTABLE, LOG_DIR, SELECTORS_FILE,
                    TIMESTAMP_FORMATS, Settings)
from infotips import attach_info_icons, tip


def _region_items():
    from PySide6.QtCore import QLocale
    items = []
    for code in sorted(phonenumbers.SUPPORTED_REGIONS):
        try:
            name = QLocale.territoryToString(QLocale.codeToTerritory(code))
        except (TypeError, ValueError):
            name = code
        items.append((f"{name} ({code}) +{phonenumbers.country_code_for_region(code)}", code))
    return sorted(items, key=lambda t: t[0].lower())


class ColorButton(QPushButton):
    def __init__(self, color: str):
        super().__init__()
        self.set_color(color)
        self.clicked.connect(self._pick)

    def set_color(self, color: str):
        self.color = color
        self.setText(color)
        self.setStyleSheet(f"background:{color}; color:#ffffff; font-weight:600;")

    def _pick(self):
        c = QColorDialog.getColor(QColor(self.color), self, "Accent colour")
        if c.isValid():
            self.set_color(c.name())


class FolderPicker(QWidget):
    def __init__(self, value: str, placeholder: str):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit(value)
        self.edit.setPlaceholderText(placeholder)
        b = QPushButton("Browse...")
        b.clicked.connect(self._browse)
        lay.addWidget(self.edit, 1)
        lay.addWidget(b)

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Choose folder", self.edit.text() or "")
        if d:
            self.edit.setText(d)

    def value(self) -> str:
        return self.edit.text().strip()


class PreferencesDialog(QDialog):
    applied = Signal()

    PAGES = ["Appearance", "Behaviour", "Language & region", "Folders", "WhatsApp",
             "Compute device", "Email", "Updates", "Security & privacy", "Advanced"]

    def __init__(self, settings: Settings, main, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.resize(900, 640)
        self.settings = settings
        self.main = main
        self.bound: list[tuple[str, QWidget, float]] = []
        outer = QVBoxLayout(self)
        body = QHBoxLayout()
        self.nav = QListWidget()
        self.nav.setFixedWidth(200)
        self.stack = QStackedWidget()
        body.addWidget(self.nav)
        body.addWidget(self.stack, 1)
        outer.addLayout(body, 1)
        for name in self.PAGES:
            self.nav.addItem(name)
            builder = getattr(self, "_page_" + name.split()[0].lower().replace("&", ""))
            page = QWidget()
            pl = QVBoxLayout(page)
            pl.setContentsMargins(12, 4, 12, 4)
            builder(pl)
            pl.addStretch(1)
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setFrameShape(QScrollArea.Shape.NoFrame)
            sc.setWidget(page)
            self.stack.addWidget(sc)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Cancel
                              | QDialogButtonBox.StandardButton.Apply
                              | QDialogButtonBox.StandardButton.RestoreDefaults)
        tip(bb.button(QDialogButtonBox.StandardButton.RestoreDefaults),
            "Put every option on the page you are viewing back to its default.")
        tip(bb.button(QDialogButtonBox.StandardButton.Ok), "Save the changes and close.")
        tip(bb.button(QDialogButtonBox.StandardButton.Cancel), "Close without saving changes "
                                                               "made since the last Apply.")
        tip(bb.button(QDialogButtonBox.StandardButton.Apply), "Save the changes and keep this "
                                                              "window open.")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.apply)
        bb.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(self._defaults_page)
        outer.addWidget(bb)
        self.load()
        attach_info_icons(self)

    # ---------------------------------------------------------------- binding
    def bind(self, key: str, widget: QWidget, info: str, scale: float = 1.0) -> QWidget:
        self.bound.append((key, widget, scale))
        widget.setProperty("prefPage", self.stack.count())
        if isinstance(widget, QFontComboBox):
            widget.currentFontChanged.connect(lambda _f, w=widget: w.setProperty("useDefault", False))
        return tip(widget, info)

    def spin(self, lo, hi, suffix="", special="") -> QSpinBox:
        s = QSpinBox()
        s.setRange(lo, hi)
        if suffix:
            s.setSuffix(suffix)
        if special:
            s.setSpecialValueText(special)
        return s

    @staticmethod
    def combo(items) -> QComboBox:
        c = QComboBox()
        for label, data in items:
            c.addItem(label, data)
        return c

    def _get(self, w: QWidget, scale: float):
        if isinstance(w, QCheckBox):
            return w.isChecked()
        if isinstance(w, QSpinBox):
            return int(round(w.value() * scale))
        if isinstance(w, QFontComboBox):
            return "" if w.currentIndex() < 0 or w.property("useDefault") else w.currentFont().family()
        if isinstance(w, QComboBox):
            return w.currentData()
        if isinstance(w, ColorButton):
            return w.color
        if isinstance(w, FolderPicker):
            return w.value()
        if isinstance(w, QLineEdit):
            return w.text()
        if isinstance(w, _RadioSet):
            return w.value()
        raise TypeError(type(w))

    def _set(self, w: QWidget, value, scale: float):
        if isinstance(w, QCheckBox):
            w.setChecked(bool(value))
        elif isinstance(w, QSpinBox):
            w.setValue(int(round(float(value) / scale)))
        elif isinstance(w, QFontComboBox):
            if value:
                w.setCurrentFont(QFont(value))
            w.setProperty("useDefault", not value)
        elif isinstance(w, QComboBox):
            w.setCurrentIndex(max(0, w.findData(value)))
        elif isinstance(w, ColorButton):
            w.set_color(value)
        elif isinstance(w, FolderPicker):
            w.edit.setText(value)
        elif isinstance(w, QLineEdit):
            w.setText(value)
        elif isinstance(w, _RadioSet):
            w.set_value(value)

    def load(self):
        for key, w, scale in self.bound:
            self._set(w, self.settings.get(key), scale)

    def apply(self):
        problems = []
        if self._v("delay_max") < self._v("delay_min") or \
                self._v("email_delay_max") < self._v("email_delay_min"):
            problems.append("The longest delay must not be shorter than the shortest delay.")
        if problems:
            QMessageBox.warning(self, "Preferences", "\n".join(problems))
            return False
        for key, w, scale in self.bound:
            self.settings.set(key, self._get(w, scale), save=False)
        self.settings.save()
        self.applied.emit()
        return True

    def _v(self, key):
        for k, w, scale in self.bound:
            if k == key:
                return self._get(w, scale)
        return self.settings.get(key)

    def _ok(self):
        if self.apply():
            self.accept()

    def _defaults_page(self):
        page = self.stack.currentIndex()
        for key, w, scale in self.bound:
            if w.property("prefPage") == page:
                self._set(w, DEFAULT_SETTINGS[key], scale)

    # ---------------------------------------------------------------- pages
    def _form(self, pl, title) -> QFormLayout:
        g = QGroupBox(title)
        f = QFormLayout(g)
        pl.addWidget(g)
        return f

    def _page_appearance(self, pl):
        f = self._form(pl, "Look")
        f.addRow("Theme", self.bind("theme", self.combo([("Follow Windows", "system"),
                                                          ("Light", "light"), ("Dark", "dark")]),
                                    "Light or dark colours, or follow the Windows setting."))
        f.addRow("Accent colour", self.bind("accent", ColorButton("#00a884"),
                                            "Colour of buttons, tabs and highlights."))
        f.addRow("Show (i) help icons", self.bind("show_info_icons", QCheckBox(),
                                                  "Show the small (i) next to controls. Takes "
                                                  "effect after restarting CommMate."))
        g = self._form(pl, "Fonts")
        ui_font = QFontComboBox()
        g.addRow("Interface font", self.bind("ui_font_family", ui_font,
                                             "Font for menus, buttons and lists. Leave on "
                                             "Segoe UI for the standard Windows look."))
        g.addRow("Interface size", self.bind("ui_font_size", self.spin(7, 20, " pt"),
                                             "Text size of the whole window."))
        g.addRow("Editor font", self.bind("editor_font_family", QFontComboBox(),
                                          "Font used while typing messages. Pick Nirmala UI "
                                          "for clear Assamese, Bengali and Hindi."))
        g.addRow("Editor size", self.bind("editor_font_size", self.spin(7, 28, " pt"),
                                          "Text size in the message editors."))
        reset = QPushButton("Use Windows default fonts")
        reset.clicked.connect(self._default_fonts)
        g.addRow("", tip(reset, "Return both fonts to the Windows default (Segoe UI)."))

    def _default_fonts(self):
        for key, w, _scale in self.bound:
            if key in ("ui_font_family", "editor_font_family"):
                w.setProperty("useDefault", True)

    def _page_behaviour(self, pl):
        f = self._form(pl, "While sending")
        f.addRow("", self.bind("confirm_before_send", QCheckBox("Ask for confirmation before "
                                                               "sending"),
                               "Show a summary (count, sender, estimated time) before each run."))
        f.addRow("", self.bind("sound_on_finish", QCheckBox("Play a sound when a run finishes"),
                               "A short Windows sound when sending is complete."))
        g = self._form(pl, "Window")
        g.addRow("", self.bind("restore_last_tab", QCheckBox("Open on the tab I used last"),
                               "Start on the tab you were using when you closed CommMate."))
        g.addRow("", self.bind("show_credits_splash", QCheckBox("Show the thank-you screen at "
                                                               "start"),
                               "The start-up screen thanking the creators of the libraries "
                               "used. The Terms screen is always shown."))
        g.addRow("Auto-lock after", self.bind("auto_lock_minutes",
                                              self.spin(0, 240, " min idle", "Never"),
                                              "Lock CommMate (master password needed) after this "
                                              "many minutes without mouse or keyboard use. "
                                              "Never locks during a running dispatch."))

    def _page_language(self, pl):
        f = self._form(pl, "Language")
        lang = self.combo([("English", "en")])
        f.addRow("Interface language", self.bind("ui_language", lang,
                                                 "Language of menus and messages. This version "
                                                 "is in English. Your messages can be in any "
                                                 "language or script."))
        g = self._form(pl, "Region and formats")
        reg = self.combo(_region_items())
        g.addRow("Default country", self.bind("default_region", reg,
                                              "Country used for phone numbers typed without a "
                                              "+country code."))
        g.addRow("Phone number display", self.bind("phone_display", self.combo(
            [("International (+91 98765 43210)", "international"),
             ("Compact (+919876543210)", "e164")]), "How numbers appear in the tables."))
        ts = self.combo([(f"{label}", fmt) for fmt, label in TIMESTAMP_FORMATS.items()])
        g.addRow("Timestamp format", self.bind("timestamp_format", ts,
                                               "Format of times in the activity log and in "
                                               "delivery reports."))
        self.l_ts = QLabel("")
        ts.currentIndexChanged.connect(lambda: self.l_ts.setText(
            "Now: " + datetime.now().astimezone().strftime(ts.currentData())))
        g.addRow("", self.l_ts)

    def _page_folders(self, pl):
        f = self._form(pl, "Folders")
        f.addRow("Reports folder", self.bind("reports_dir", FolderPicker("", "Default: in the data folder"),
                                             "Where delivery reports are saved automatically."))
        f.addRow("Import folder", self.bind("import_dir", FolderPicker("", "Default: your user folder"),
                                            "Folder the Import dialog opens in."))
        f.addRow("Attachments folder", self.bind("attachments_dir",
                                                 FolderPicker("", "Default: your user folder"),
                                                 "Folder for per-recipient attachments named in "
                                                 "the spreadsheet's Attachment column. Files "
                                                 "outside it are refused for safety."))
        g = self._form(pl, "Reports")
        g.addRow("", self.bind("auto_save_report", QCheckBox("Save a report automatically "
                                                            "after every run"),
                               "A CSV report is written to the reports folder at the end of "
                               "each run."))
        g.addRow("File name", self.bind("report_name_pattern", QLineEdit(),
                                        "Pattern for report file names. {channel}, {date} and "
                                        "{time} are filled in."))
        h = self._form(pl, "Data location")
        h.addRow("Data folder", QLabel(str(DATA_DIR)))
        h.addRow("Mode", QLabel("Portable (beside the program)" if IS_PORTABLE else
                                "Installed (your Windows user profile)"))

    def _page_whatsapp(self, pl):
        f = self._form(pl, "Pace (protects your number)")
        f.addRow("Shortest delay", self.bind("delay_min", self.spin(3, 3600, " s"),
                                             "Shortest random wait between two messages."))
        f.addRow("Longest delay", self.bind("delay_max", self.spin(3, 3600, " s"),
                                            "Longest random wait between two messages."))
        f.addRow("Break after every", self.bind("batch_size", self.spin(0, 1000, " messages", "Never"),
                                                "Take a longer pause after this many messages."))
        f.addRow("Break length from", self.bind("batch_break_min", self.spin(0, 240, " min"),
                                                "Shortest length of the longer pause.", 60))
        f.addRow("Break length to", self.bind("batch_break_max", self.spin(0, 240, " min"),
                                              "Longest length of the longer pause.", 60))
        g = self._form(pl, "Sending")
        g.addRow("Per-message timeout", self.bind("send_timeout", self.spin(30, 900, " s"),
                                                  "How long to wait for one message, including "
                                                  "uploading a file. Raise it for big videos."))
        g.addRow("", self.bind("skip_duplicates", QCheckBox("Skip duplicate recipients in a run"),
                               "Send only once to a number or address listed twice."))
        g.addRow("Auto-pause after", self.bind("auto_pause_failures",
                                               self.spin(0, 50, " failures", "Never"),
                                               "Pause when this many technical errors happen in "
                                               "a row (for example the internet dropped)."))
        h = self._form(pl, "Browser")
        h.addRow("Browser", self.bind("browser", self.combo(
            [("Bundled Chromium (falls back to Edge)", "bundled"),
             ("Microsoft Edge installed on this PC", "msedge")]),
            "Which browser runs WhatsApp Web. Changes apply when you pair again."))
        h.addRow("", self.bind("show_browser", QCheckBox("Show the automation browser window"),
                               "For troubleshooting: watch WhatsApp Web being controlled."))

    def _page_compute(self, pl):
        f = self._form(pl, "Compute device")
        rs = _RadioSet([("Automatic: graphics card (GPU) when it works, CPU otherwise", "auto"),
                        ("Prefer the graphics card (NVIDIA or other GPU)", "gpu"),
                        ("CPU only", "cpu")])
        f.addRow(self.bind("compute_device", rs,
                           "CommMate has no AI models. The only heavy work is the browser that "
                           "draws WhatsApp Web; this chooses whether that drawing uses the "
                           "graphics card. If the GPU fails or runs out of memory, CommMate "
                           "restarts the browser on the CPU automatically."))
        status = getattr(self.main.engine, "compute_label", "") or "not started yet"
        info = QLabel(f"In use now: {status}. Changes apply the next time WhatsApp is paired "
                      "or CommMate restarts.\nEmail sending uses only a network connection, "
                      "so it needs no CPU or GPU choice.")
        info.setWordWrap(True)
        info.setProperty("muted", True)
        f.addRow(info)

    def _page_email(self, pl):
        f = self._form(pl, "Pace (protects your account)")
        f.addRow("Shortest delay", self.bind("email_delay_min", self.spin(1, 3600, " s"),
                                             "Shortest random wait between two emails."))
        f.addRow("Longest delay", self.bind("email_delay_max", self.spin(1, 3600, " s"),
                                            "Longest random wait between two emails."))
        f.addRow("At most", self.bind("email_per_hour", self.spin(0, 5000, " emails per hour", "No limit"),
                                      "Stay under your provider's limit. Gmail allows about "
                                      "500 a day for personal accounts."))
        f.addRow("Break after every", self.bind("email_batch_size",
                                                self.spin(0, 5000, " emails", "Never"),
                                                "Take a longer pause after this many emails."))
        f.addRow("Break length from", self.bind("email_batch_break_min", self.spin(0, 240, " min"),
                                                "Shortest length of the longer pause.", 60))
        f.addRow("Break length to", self.bind("email_batch_break_max", self.spin(0, 240, " min"),
                                              "Longest length of the longer pause.", 60))
        f.addRow("Server timeout", self.bind("email_timeout", self.spin(10, 600, " s"),
                                             "How long to wait for the mail server."))
        g = self._form(pl, "Content")
        g.addRow("", self.bind("email_plain_alternative",
                               QCheckBox("Include a plain-text copy with formatted emails"),
                               "Recommended. Mail programs that can't show formatting use it, "
                               "and spam filters trust mixed-format mail more."))
        g.addRow("", self.bind("email_optout_footer", QCheckBox("Add an opt-out line at the end"),
                               "Adds the sentence below to every email."))
        g.addRow("Opt-out text", self.bind("email_optout_text", QLineEdit(),
                                           "The opt-out sentence added at the end."))
        g.addRow("", self.bind("email_list_unsubscribe",
                               QCheckBox("Add an unsubscribe header (mailto)"),
                               "Lets Gmail and Outlook show an 'Unsubscribe' link that emails "
                               "you. Reduces spam complaints."))
        g.addRow("", self.bind("email_save_to_sent", QCheckBox("Save copies to Sent when IMAP "
                                                              "is set up"),
                               "Uses the IMAP settings of your email account."))
        g.addRow("Attachment limit", self.bind("email_max_attachment_mb", self.spin(1, 150, " MB"),
                                               "Largest total attachment size per email. Most "
                                               "providers accept 20 to 25 MB."))

    def _page_updates(self, pl):
        f = self._form(pl, "Updates")
        f.addRow("", self.bind("check_updates_on_start", QCheckBox("Check for updates when "
                                                                  "CommMate starts"),
                               "Asks GitHub once at start-up whether a newer version exists. "
                               "Nothing is downloaded or installed automatically."))
        b = tip(QPushButton("Check now"), "Check GitHub for a newer release now.")
        b.clicked.connect(self.main.check_updates_manual)
        last = self.settings.get("last_update_check") or "never"
        f.addRow(b, QLabel(f"Last checked: {last}"))

    def _page_security(self, pl):
        f = self._form(pl, "Master password")
        self.pw_cur = tip(QLineEdit(), "Your current master password.")
        self.pw_new = tip(QLineEdit(), "At least 8 characters with a letter and a number.")
        self.pw_new2 = tip(QLineEdit(), "Type the new password again.")
        for e in (self.pw_cur, self.pw_new, self.pw_new2):
            e.setEchoMode(QLineEdit.EchoMode.Password)
        f.addRow("Current", self.pw_cur)
        f.addRow("New", self.pw_new)
        f.addRow("Confirm", self.pw_new2)
        b = tip(QPushButton("Change master password"), "Save the new master password.")
        b.clicked.connect(self._change_pw)
        f.addRow("", b)
        g = self._form(pl, "Saved sign-ins")
        fb = tip(QPushButton("Forget saved email password and Microsoft sign-in"),
                 "Deletes the encrypted email password and Microsoft token from this PC.")
        fb.clicked.connect(self.main.forget_email_secrets)
        g.addRow(fb)
        h = self._form(pl, "Logs")
        h.addRow("Log detail", self.bind("log_level", self.combo(
            [("Normal", "INFO"), ("Detailed (for troubleshooting)", "DEBUG"),
             ("Warnings only", "WARNING")]),
            "How much is written to the log file. Passwords are never logged."))
        lb = tip(QPushButton("Open logs folder"), "Show the log files in File Explorer.")
        lb.clicked.connect(lambda: self.main.open_path(LOG_DIR))
        h.addRow(lb)

    def _change_pw(self):
        from auth import AuthError
        if self.pw_new.text() != self.pw_new2.text():
            QMessageBox.warning(self, "Master password", "The new passwords do not match.")
            return
        try:
            self.main.auth.change_password(self.pw_cur.text(), self.pw_new.text())
        except AuthError as exc:
            QMessageBox.warning(self, "Master password", str(exc))
            return
        for e in (self.pw_cur, self.pw_new, self.pw_new2):
            e.clear()
        QMessageBox.information(self, "Master password", "Master password changed.")

    def _page_advanced(self, pl):
        f = self._form(pl, "WhatsApp Web fixes")
        b = tip(QPushButton("Open selector override folder"),
                "If a WhatsApp Web update breaks sending, a selectors.json file here can fix it "
                "without reinstalling. See Help > Troubleshooting.")
        b.clicked.connect(lambda: self.main.open_path(SELECTORS_FILE.parent))
        f.addRow(b)
        g = self._form(pl, "Reset")
        r = tip(QPushButton("Reset ALL preferences to defaults"),
                "Every option on every page goes back to its default. Your password, accounts "
                "and WhatsApp link are not touched.")
        r.clicked.connect(self._reset_all)
        g.addRow(r)

    def _reset_all(self):
        if QMessageBox.question(self, "Reset", "Reset every preference to its default?"
                                ) == QMessageBox.StandardButton.Yes:
            self.settings.reset()
            self.load()
            self.applied.emit()


class _RadioSet(QWidget):
    def __init__(self, options):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.buttons = []
        for label, data in options:
            r = QRadioButton(label)
            r.setProperty("value", data)
            lay.addWidget(r)
            self.buttons.append(r)
        self.buttons[0].setChecked(True)

    def value(self):
        for b in self.buttons:
            if b.isChecked():
                return b.property("value")
        return self.buttons[0].property("value")

    def set_value(self, v):
        for b in self.buttons:
            b.setChecked(b.property("value") == v)

