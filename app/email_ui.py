"""
email_ui.py - Email screens: the outgoing-server dialog and the Email tab
(subject, formatted body, attachments, live preview, test send).
"""
from __future__ import annotations

import copy
import html as htmlmod
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QKeySequence, QShortcut, QTextCharFormat, QTextListFormat
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QMenu,
                               QMessageBox, QPushButton, QRadioButton, QSpinBox, QSplitter,
                               QTextBrowser, QTextEdit, QToolButton, QVBoxLayout, QWidget)

import email_engine as ee
import secrets_store
from contacts import Recipient, render_message, unknown_tags
from infotips import attach_info_icons, set_shown, tip
from workers import BackgroundTask

SEC_LABELS = [("SSL/TLS (usually port 465)", "ssl"), ("STARTTLS (usually port 587)", "starttls"),
              ("None - internal relay only, no sign-in", "none")]
AUTH_LABELS = [("Password or app password", "password"),
               ("Sign in with Microsoft (Outlook, Hotmail, Microsoft 365)", "microsoft"),
               ("No sign-in (internal relay)", "none")]


def _combo(items, current) -> QComboBox:
    c = QComboBox()
    for label, data in items:
        c.addItem(label, data)
    i = c.findData(current)
    c.setCurrentIndex(max(0, i))
    return c


# =================================================================== account dialog
class EmailAccountDialog(QDialog):
    """Configure the outgoing server: Automatic or Manual."""

    def __init__(self, account: ee.EmailAccount, store: ee.AccountStore, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Email account and outgoing server")
        self.setMinimumWidth(640)
        self.store = store
        self.acc = copy.deepcopy(account)          # edited copy; applied on Save
        self._cancel_ms = threading.Event()
        self._tasks = []
        lay = QVBoxLayout(self)

        # ---- sender
        who = QGroupBox("Sender")
        f = QFormLayout(who)
        self.e_email = tip(QLineEdit(self.acc.email),
                           "The address your emails come from. It must belong to the mail "
                           "account you sign in with.")
        self.e_name = tip(QLineEdit(self.acc.display_name),
                          "The name recipients see next to your address, e.g. Sasanka Boruah.")
        self.e_reply = tip(QLineEdit(self.acc.reply_to),
                           "Optional. Replies go to this address instead of the sender address.")
        f.addRow("Email address", self.e_email)
        f.addRow("Display name", self.e_name)
        f.addRow("Reply-To (optional)", self.e_reply)
        lay.addWidget(who)

        # ---- mode
        mode = QGroupBox("Outgoing server setup")
        ml = QVBoxLayout(mode)
        row = QHBoxLayout()
        self.r_auto = tip(QRadioButton("Automatic"),
                          "CommMate finds the server settings from your email address: first "
                          "its built-in list (Gmail, Outlook, Yahoo, Zoho, iCloud...), then, if "
                          "allowed, your domain's mail records and Mozilla's online database.")
        self.r_manual = tip(QRadioButton("Manual"),
                            "Type the server name, port and security yourself, as given by "
                            "your email provider or IT department.")
        grp = QButtonGroup(self)
        grp.addButton(self.r_auto)
        grp.addButton(self.r_manual)
        (self.r_manual if self.acc.mode == "manual" else self.r_auto).setChecked(True)
        row.addWidget(self.r_auto)
        row.addWidget(self.r_manual)
        row.addStretch(1)
        self.c_online = tip(QCheckBox("Allow online look-up"),
                            "Lets automatic setup query your domain's MX records and Mozilla's "
                            "ISP database over the internet. Nothing about you is sent except "
                            "the domain name.")
        self.c_online.setChecked(True)
        self.b_detect = tip(QPushButton("Detect settings"),
                            "Look up the outgoing server for the email address above.")
        row.addWidget(self.c_online)
        row.addWidget(self.b_detect)
        ml.addLayout(row)
        self.l_provider = QLabel("")
        self.l_provider.setWordWrap(True)
        self.l_provider.setProperty("muted", True)
        ml.addWidget(self.l_provider)
        lay.addWidget(mode)

        # ---- server
        srv = QGroupBox("SMTP (sending)")
        sf = QFormLayout(srv)
        self.e_host = tip(QLineEdit(self.acc.smtp_host), "Outgoing mail server, e.g. smtp.gmail.com.")
        self.s_port = tip(QSpinBox(), "465 for SSL/TLS, 587 for STARTTLS, 25 for internal relays.")
        self.s_port.setRange(1, 65535)
        self.s_port.setValue(int(self.acc.smtp_port or 465))
        self.c_sec = tip(_combo(SEC_LABELS, self.acc.smtp_security),
                         "How the connection is encrypted. CommMate never sends a password "
                         "over an unencrypted connection.")
        self.c_auth = tip(_combo(AUTH_LABELS, self.acc.auth),
                          "How CommMate signs in. Gmail, Yahoo and iCloud need an App Password. "
                          "Outlook.com and Microsoft 365 need 'Sign in with Microsoft'.")
        sf.addRow("Server", self.e_host)
        sf.addRow("Port", self.s_port)
        sf.addRow("Security", self.c_sec)
        sf.addRow("Sign-in method", self.c_auth)
        self.e_user = tip(QLineEdit(self.acc.username),
                          "Usually your full email address.")
        self.e_pass = tip(QLineEdit(self.acc.password),
                          "Your password or app password. If you tick 'Remember' it is kept "
                          "in the " + secrets_store.backend_name() + ", never in plain text.")
        self.e_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self.c_show = tip(QCheckBox("Show"), "Show the password while typing.")
        self.c_remember = tip(QCheckBox("Remember password on this computer"),
                              "Saves the password in the " + secrets_store.backend_name() +
                              ". Untick to be asked every time CommMate starts.")
        self.c_remember.setChecked(self.acc.remember_password)
        pw_row = QHBoxLayout()
        pw_row.addWidget(self.e_pass, 1)
        pw_row.addWidget(self.c_show)
        self.l_user = QLabel("User name")
        self.l_pass = QLabel("Password")
        sf.addRow(self.l_user, self.e_user)
        sf.addRow(self.l_pass, pw_row)
        sf.addRow("", self.c_remember)
        lay.addWidget(srv)

        # ---- microsoft
        self.ms_box = QGroupBox("Microsoft sign-in")
        mf = QFormLayout(self.ms_box)
        self.e_client = tip(QLineEdit(self.acc.ms_client_id),
                            "Application (client) ID of your free Microsoft Entra app "
                            "registration. Help > Email > Microsoft accounts shows how to get "
                            "one in five minutes.")
        self.c_tenant = tip(_combo([("Personal accounts (Outlook.com, Hotmail)", "consumers"),
                                    ("Work or school (Microsoft 365)", "organizations"),
                                    ("Both", "common")], self.acc.ms_tenant),
                            "Which kind of Microsoft account you sign in with.")
        self.b_ms = tip(QPushButton("Sign in with Microsoft..."),
                        "Opens Microsoft's sign-in page in your browser and shows a short code "
                        "to enter there. CommMate never sees your Microsoft password.")
        self.l_ms = QLabel("Signed in." if self.acc.ms_refresh_token else "Not signed in.")
        mf.addRow("Client ID", self.e_client)
        mf.addRow("Account type", self.c_tenant)
        ms_row = QHBoxLayout()
        ms_row.addWidget(self.b_ms)
        ms_row.addWidget(self.l_ms, 1)
        mf.addRow("", ms_row)
        lay.addWidget(self.ms_box)

        # ---- imap
        im = QGroupBox("Copy to Sent folder (IMAP, optional)")
        imf = QFormLayout(im)
        self.c_imap = tip(QCheckBox("Save a copy of every sent email in my Sent folder"),
                          "Gmail, Outlook and Yahoo already do this by themselves, so CommMate "
                          "skips it for them. Turn it on for other servers.")
        self.c_imap.setChecked(self.acc.imap_enabled)
        self.e_ihost = tip(QLineEdit(self.acc.imap_host), "Incoming (IMAP) server, e.g. imap.zoho.com.")
        self.s_iport = tip(QSpinBox(), "993 for SSL/TLS, 143 for STARTTLS.")
        self.s_iport.setRange(1, 65535)
        self.s_iport.setValue(int(self.acc.imap_port or 993))
        self.c_isec = tip(_combo([("SSL/TLS (usually port 993)", "ssl"),
                                  ("STARTTLS (usually port 143)", "starttls")],
                                 self.acc.imap_security), "IMAP encryption.")
        self.e_sent = tip(QLineEdit(self.acc.sent_folder),
                          "Leave empty to find the Sent folder automatically.")
        imf.addRow("", self.c_imap)
        imf.addRow("IMAP server", self.e_ihost)
        imf.addRow("Port", self.s_iport)
        imf.addRow("Security", self.c_isec)
        imf.addRow("Sent folder", self.e_sent)
        lay.addWidget(im)

        # ---- status + buttons
        self.l_status = QLabel("")
        self.l_status.setWordWrap(True)
        self.l_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.l_status)
        bb = QHBoxLayout()
        self.b_test = tip(QPushButton("Test connection"),
                          "Connects and signs in without sending anything.")
        bb.addWidget(self.b_test)
        bb.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                        | QDialogButtonBox.StandardButton.Cancel)
        tip(self.buttons.button(QDialogButtonBox.StandardButton.Save),
            "Save the account. The password goes to the " + secrets_store.backend_name() + ".")
        tip(self.buttons.button(QDialogButtonBox.StandardButton.Cancel), "Close without saving.")
        bb.addWidget(self.buttons)
        lay.addLayout(bb)

        self.b_detect.clicked.connect(self._detect)
        self.r_auto.toggled.connect(self._mode_changed)
        self.c_auth.currentIndexChanged.connect(self._auth_changed)
        self.c_sec.currentIndexChanged.connect(self._sec_changed)
        self.c_show.toggled.connect(lambda on: self.e_pass.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        self.c_imap.toggled.connect(self._imap_changed)
        self.b_test.clicked.connect(self._test)
        self.b_ms.clicked.connect(self._ms_sign_in)
        self.buttons.accepted.connect(self._save)
        self.buttons.rejected.connect(self.reject)
        attach_info_icons(self)
        self._mode_changed()
        self._auth_changed()
        self._imap_changed()
        self._show_provider_note()

    # ---------------------------------------------------------------- ui state
    def _mode_changed(self, *_):
        manual = self.r_manual.isChecked()
        for w in (self.e_host, self.s_port, self.c_sec):
            w.setEnabled(manual)
        self.b_detect.setEnabled(not manual)
        self.c_online.setEnabled(not manual)

    def _auth_changed(self, *_):
        auth = self.c_auth.currentData()
        pw = auth == "password"
        for w in (self.e_pass, self.c_show, self.c_remember, self.l_pass):
            set_shown(w, pw)
        for w in (self.e_user, self.l_user):
            set_shown(w, auth != "none")
        self.ms_box.setVisible(auth == "microsoft")

    def _sec_changed(self, *_):
        sec = self.c_sec.currentData()
        if sec == "none" and self.c_auth.currentData() != "none":
            self.c_auth.setCurrentIndex(self.c_auth.findData("none"))
        if self.r_manual.isChecked() and self.s_port.value() in (25, 465, 587):
            self.s_port.setValue({"ssl": 465, "starttls": 587, "none": 25}[sec])

    def _imap_changed(self, *_):
        for w in (self.e_ihost, self.s_iport, self.c_isec, self.e_sent):
            w.setEnabled(self.c_imap.isChecked())

    def _show_provider_note(self, preset: ee.Preset | None = None, how: str = ""):
        if preset is None:
            self.l_provider.setText(f"Current: {self.acc.provider}" if self.acc.provider else
                                    "Enter your email address, then click Detect settings.")
            return
        txt = f"Found <b>{htmlmod.escape(preset.name)}</b> via {htmlmod.escape(how)}: " \
              f"{preset.smtp_host}:{preset.smtp_port} ({preset.smtp_security.upper()})."
        if preset.note:
            txt += "<br>" + htmlmod.escape(preset.note)
        self.l_provider.setText(txt)

    # ---------------------------------------------------------------- collect
    def _collect(self) -> ee.EmailAccount:
        a = self.acc
        a.email = self.e_email.text().strip()
        a.display_name = self.e_name.text().strip()
        a.reply_to = self.e_reply.text().strip()
        a.mode = "manual" if self.r_manual.isChecked() else "automatic"
        a.smtp_host = self.e_host.text().strip()
        a.smtp_port = self.s_port.value()
        a.smtp_security = self.c_sec.currentData()
        a.auth = self.c_auth.currentData()
        a.username = self.e_user.text().strip() or a.email
        a.password = self.e_pass.text()
        a.remember_password = self.c_remember.isChecked()
        a.ms_client_id = self.e_client.text().strip()
        a.ms_tenant = self.c_tenant.currentData()
        a.imap_enabled = self.c_imap.isChecked()
        a.imap_host = self.e_ihost.text().strip()
        a.imap_port = self.s_iport.value()
        a.imap_security = self.c_isec.currentData()
        a.sent_folder = self.e_sent.text().strip()
        return a

    def _load_into_fields(self):
        a = self.acc
        self.e_host.setText(a.smtp_host)
        self.s_port.setValue(int(a.smtp_port))
        self.c_sec.setCurrentIndex(max(0, self.c_sec.findData(a.smtp_security)))
        self.c_auth.setCurrentIndex(max(0, self.c_auth.findData(a.auth)))
        self.e_user.setText(a.username)
        self.e_ihost.setText(a.imap_host)
        self.s_iport.setValue(int(a.imap_port))
        self.c_tenant.setCurrentIndex(max(0, self.c_tenant.findData(a.ms_tenant)))

    def _busy(self, on: bool, text: str = ""):
        for b in (self.b_test, self.b_detect, self.b_ms):
            b.setEnabled(not on)
        self.buttons.setEnabled(not on)
        if text:
            self.l_status.setText(text)
        if not on:
            self._mode_changed()

    def _run(self, fn, done, *args):
        self._tasks.append(BackgroundTask(fn, done, *args).start())

    # ---------------------------------------------------------------- actions
    def _detect(self):
        email = self.e_email.text().strip()
        self._busy(True, "Looking up the server settings...")
        self._run(ee.autodetect, self._detected, email, self.c_online.isChecked())

    def _detected(self, result, err):
        self._busy(False)
        if err:
            self.l_status.setText(f"Look-up failed: {err}")
            return
        preset, how = result
        if preset is None:
            self.l_status.setText(how)
            return
        self._collect()
        self.acc.username = self.acc.username or self.acc.email
        ee.apply_preset(self.acc, preset)
        self._load_into_fields()
        self._show_provider_note(preset, how)
        self.l_status.setText("Settings filled in. Enter your password (or sign in), then "
                              "click Test connection.")

    def _test(self):
        acc = self._collect()
        probs = acc.problems()
        if probs:
            self.l_status.setText("<b>Please fix:</b> " + htmlmod.escape(probs[0]))
            return
        self._busy(True, "Connecting...")
        self._run(lambda a: ee.EmailSession(copy.deepcopy(a), 30).test(), self._tested, acc)

    def _tested(self, result, err):
        self._busy(False)
        if err:
            self.l_status.setText("<b style='color:#d42a3c'>Failed:</b> " +
                                  htmlmod.escape(str(err)))
        else:
            self.l_status.setText("<b style='color:#008069'>Success.</b> " +
                                  htmlmod.escape(result).replace("\n", "<br>"))

    def _ms_sign_in(self):
        acc = self._collect()
        if not acc.ms_client_id:
            self.l_status.setText("Enter the Application (client) ID first. See Help > Email > "
                                  "Microsoft accounts.")
            return
        self._busy(True, "Contacting Microsoft...")
        self._cancel_ms.clear()
        self._run(lambda a: ee.MicrosoftAuth(a).start_device_flow(), self._ms_flow, acc)

    def _ms_flow(self, flow, err):
        if err:
            self._busy(False, f"Microsoft sign-in failed: {err}")
            return
        url = flow.get("verification_uri", "https://microsoft.com/devicelogin")
        code = flow.get("user_code", "")
        if not url.startswith("https://"):
            self._busy(False, "Microsoft returned an unexpected sign-in address.")
            return
        QDesktopServices.openUrl(QUrl(url))
        self.l_status.setText(f"Your browser opened {htmlmod.escape(url)}. Enter this code there: "
                              f"<b style='font-size:13pt'>{htmlmod.escape(code)}</b><br>"
                              "Waiting for you to finish signing in...")
        self._run(lambda a, f: ee.MicrosoftAuth(a).poll(f, self._cancel_ms), self._ms_done,
                  self.acc, flow)

    def _ms_done(self, _res, err):
        self._busy(False)
        if err:
            self.l_status.setText(f"Microsoft sign-in did not finish: {htmlmod.escape(str(err))}")
            return
        self.l_ms.setText("Signed in.")
        self.l_status.setText("Signed in with Microsoft. Click Test connection, then Save.")

    def _save(self):
        acc = self._collect()
        probs = acc.problems()
        if probs:
            QMessageBox.warning(self, "Email account", "\n".join("- " + p for p in probs))
            return
        if acc.auth == "password" and not acc.password:
            if QMessageBox.question(self, "Email account", "No password entered. Save anyway?"
                                    ) != QMessageBox.StandardButton.Yes:
                return
        warnings = self.store.save(acc)
        if warnings:
            QMessageBox.information(self, "Email account", "\n".join(warnings))
        self.accept()

    def reject(self):
        self._cancel_ms.set()
        super().reject()


# =================================================================== email tab
class EmailTab(QWidget):
    """Compose an email mail-merge."""

    changed = Signal()

    def __init__(self, main, parent=None):
        super().__init__(parent)
        self.main = main
        self.attachments: list[str] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 12, 18, 12)
        lay.setSpacing(8)

        acc_row = QHBoxLayout()
        self.l_account = QLabel("")
        self.l_account.setWordWrap(True)
        self.b_account = tip(QPushButton("Configure outgoing server..."),
                             "Set the sender address and the SMTP server (Automatic or "
                             "Manual). Required before sending email.")
        self.b_account.setProperty("kind", "primary")
        self.b_test = tip(QPushButton("Send test email to myself"),
                          "Sends the first recipient's personalised email to your own "
                          "address so you can check how it looks.")
        acc_row.addWidget(self.l_account, 1)
        acc_row.addWidget(self.b_account)
        acc_row.addWidget(self.b_test)
        lay.addLayout(acc_row)

        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        subj_row = QHBoxLayout()
        subj_row.addWidget(QLabel("Subject"))
        self.e_subject = tip(QLineEdit(), "Email subject. Merge tags such as {Name} work here "
                                          "too. Avoid ALL CAPS and lots of !!! (spam filters "
                                          "dislike them).")
        self.e_subject.setPlaceholderText("e.g. Meeting on {Var2}, {Name}")
        subj_row.addWidget(self.e_subject, 1)
        ll.addLayout(subj_row)

        tools = QHBoxLayout()
        self.c_format = tip(_combo([("Formatted (HTML)", "html"), ("Plain text", "plain")], "html"),
                            "Formatted mail can use bold, italics, lists and links. Plain text is "
                            "the simplest and least likely to be filtered.")
        tools.addWidget(self.c_format)
        self.fmt_buttons = []
        for label, tiptext, fn in (("B", "Bold (Ctrl+B)", self._bold),
                                   ("I", "Italic (Ctrl+I)", self._italic),
                                   ("U", "Underline (Ctrl+U)", self._underline),
                                   ("• List", "Bulleted list", self._bullets),
                                   ("Link", "Turn the selected text into a link", self._link),
                                   ("Clear", "Remove formatting from the selection", self._clear)):
            b = tip(QToolButton(), tiptext)
            b.setText(label)
            b.clicked.connect(fn)
            tools.addWidget(b)
            self.fmt_buttons.append(b)
        self.b_tags = tip(QToolButton(), "Insert a merge tag. Every column in your spreadsheet "
                                         "is available, e.g. a column 'Room No' is {Room_No}.")
        self.b_tags.setText("Insert tag")
        self.b_tags.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.tag_menu = QMenu(self.b_tags)
        self.tag_menu.aboutToShow.connect(self._fill_tag_menu)
        self.b_tags.setMenu(self.tag_menu)
        tools.addWidget(self.b_tags)
        tools.addStretch(1)
        ll.addLayout(tools)

        self.body = tip(QTextEdit(), "The email body. Merge tags like {Name}, {Var1} are "
                                     "replaced for every recipient. Values are inserted safely "
                                     "(HTML characters in your data are escaped).")
        self.body.setAcceptRichText(True)
        self.body.setPlaceholderText("Dear {Name|friend},\n\nYour appointment is in {Var1} "
                                     "on {Var2}.\n\nRegards,\nSasanka")
        ll.addWidget(self.body, 1)
        self.l_warn = QLabel("")
        self.l_warn.setProperty("tone", "warn")
        ll.addWidget(self.l_warn)

        att = QGroupBox("Attachments")
        al = QVBoxLayout(att)
        self.att_list = QListWidget()
        self.att_list.setMaximumHeight(90)
        ab = QHBoxLayout()
        self.b_add_att = tip(QPushButton("Add files..."), "Attach files that every recipient "
                                                          "receives (PDF, images, documents...).")
        self.b_rm_att = tip(QPushButton("Remove"), "Remove the selected attachment.")
        ab.addWidget(self.b_add_att)
        ab.addWidget(self.b_rm_att)
        ab.addStretch(1)
        self.l_att_dir = QLabel("")
        self.l_att_dir.setWordWrap(True)
        self.l_att_dir.setProperty("muted", True)
        al.addWidget(self.att_list)
        al.addLayout(ab)
        al.addWidget(self.l_att_dir)
        ll.addWidget(att)
        split.addWidget(left)

        right = QFrame(objectName="previewPane")
        rl = QVBoxLayout(right)
        rl.addWidget(QLabel("<b>Live preview</b>"))
        self.c_preview = tip(QComboBox(), "Choose a recipient to see exactly what they will "
                                          "receive.")
        rl.addWidget(self.c_preview)
        self.l_psubj = QLabel("")
        self.l_psubj.setWordWrap(True)
        rl.addWidget(self.l_psubj)
        self.preview = tip(QTextBrowser(), "Exactly what the chosen recipient will receive, "
                                           "with their details filled in.")
        self.preview.setOpenLinks(False)
        rl.addWidget(self.preview, 1)
        split.addWidget(right)
        split.setSizes([620, 420])
        lay.addWidget(split, 1)

        self.b_account.clicked.connect(main.configure_email)
        self.b_test.clicked.connect(main.send_test_email)
        self.e_subject.textChanged.connect(self._changed)
        self.body.textChanged.connect(self._changed)
        self.c_format.currentIndexChanged.connect(self._format_changed)
        self.c_preview.currentIndexChanged.connect(self.update_preview)
        for keys, fn in (("Ctrl+B", self._bold), ("Ctrl+I", self._italic), ("Ctrl+U", self._underline)):
            sc = QShortcut(QKeySequence(keys), self.body)
            sc.setContext(Qt.ShortcutContext.WidgetShortcut)
            sc.activated.connect(fn)
        self.b_add_att.clicked.connect(self._add_files)
        self.b_rm_att.clicked.connect(self._remove_file)
        self.refresh_account()

    # ------------------------------------------------------------- formatting
    def _merge(self, fmt: QTextCharFormat):
        cur = self.body.textCursor()
        cur.mergeCharFormat(fmt)
        self.body.mergeCurrentCharFormat(fmt)

    def _bold(self):
        f = QTextCharFormat()
        f.setFontWeight(QFont.Weight.Normal if self.body.fontWeight() > QFont.Weight.Normal
                        else QFont.Weight.Bold)
        self._merge(f)

    def _italic(self):
        f = QTextCharFormat()
        f.setFontItalic(not self.body.fontItalic())
        self._merge(f)

    def _underline(self):
        f = QTextCharFormat()
        f.setFontUnderline(not self.body.fontUnderline())
        self._merge(f)

    def _bullets(self):
        self.body.textCursor().createList(QTextListFormat.Style.ListDisc)

    def _link(self):
        cur = self.body.textCursor()
        if not cur.hasSelection():
            QMessageBox.information(self, "Link", "Select the text to turn into a link first.")
            return
        url, ok = QInputDialog.getText(self, "Link", "Web address (https://...)")
        url = url.strip()
        if not ok or not url:
            return
        if not url.lower().startswith(("https://", "http://", "mailto:")):
            QMessageBox.warning(self, "Link", "Use an address starting with https://, "
                                              "http:// or mailto:.")
            return
        f = QTextCharFormat()
        f.setAnchor(True)
        f.setAnchorHref(url)
        f.setFontUnderline(True)
        cur.mergeCharFormat(f)

    def _clear(self):
        cur = self.body.textCursor()
        cur.setCharFormat(QTextCharFormat())

    def _format_changed(self):
        html_mode = self.c_format.currentData() == "html"
        if not html_mode and self.body.toPlainText() != self.body.toHtml():
            self.body.setPlainText(self.body.toPlainText())
        self.body.setAcceptRichText(html_mode)
        for b in self.fmt_buttons:
            b.setEnabled(html_mode)
        self._changed()

    def _fill_tag_menu(self):
        self.tag_menu.clear()
        for tag in sorted(self.main.known_tags()):
            label = "{" + (tag.capitalize() if tag in ("name", "phone", "email") else
                           tag.title() if tag.startswith("var") else tag) + "}"
            act = self.tag_menu.addAction(label)
            act.triggered.connect(lambda _=False, t=label: self._insert_tag(t))

    def _insert_tag(self, tag: str):
        target = self.e_subject if self.e_subject.hasFocus() else self.body
        target.insert(tag) if isinstance(target, QLineEdit) else target.insertPlainText(tag)

    # ------------------------------------------------------------- attachments
    def _add_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Attach files",
                                                str(self.main.settings.folder("attachments_dir")))
        for f in files:
            if f not in self.attachments:
                self.attachments.append(f)
                size = Path(f).stat().st_size / 1024 / 1024
                self.att_list.addItem(f"{Path(f).name}  ({size:.1f} MB)")
        self._changed()

    def _remove_file(self):
        row = self.att_list.currentRow()
        if row >= 0:
            self.att_list.takeItem(row)
            del self.attachments[row]
            self._changed()

    # ------------------------------------------------------------- data
    def template(self) -> ee.EmailTemplate:
        s = self.main.settings
        html_mode = self.c_format.currentData() == "html"
        return ee.EmailTemplate(
            subject=self.e_subject.text(),
            body_html=self.body.toHtml() if html_mode else "",
            body_text=self.body.toPlainText(),
            attachments=list(self.attachments),
            attachments_dir=str(s.folder("attachments_dir")),
            plain_alternative=bool(s.get("email_plain_alternative")),
            optout_footer=bool(s.get("email_optout_footer")),
            optout_text=s.get("email_optout_text"),
            list_unsubscribe=bool(s.get("email_list_unsubscribe")),
            max_attachment_mb=int(s.get("email_max_attachment_mb")))

    def problems(self) -> list[str]:
        out = []
        if not self.e_subject.text().strip():
            out.append("The email subject is empty.")
        if not self.body.toPlainText().strip():
            out.append("The email body is empty.")
        unk = unknown_tags(self.e_subject.text() + " " + self.body.toPlainText(),
                           self.main.known_tags())
        if unk:
            out.append("Unknown merge tags: " + ", ".join("{" + u + "}" for u in unk))
        for f in self.attachments:
            if not Path(f).is_file():
                out.append(f"Attachment no longer exists: {Path(f).name}")
        return out

    def refresh_account(self):
        a = self.main.email_account
        if a.email:
            how = {"microsoft": "Microsoft sign-in", "password": "password",
                   "none": "no sign-in"}.get(a.auth, a.auth)
            self.l_account.setText(f"<b>Sender:</b> {htmlmod.escape(a.display_name or '')} "
                                   f"&lt;{htmlmod.escape(a.email)}&gt; via "
                                   f"{htmlmod.escape(a.smtp_host)}:{a.smtp_port} ({how})")
        else:
            self.l_account.setText("<b>No email account yet.</b> Click 'Configure outgoing "
                                   "server' to set one up.")
        self.l_att_dir.setText("Per-recipient files: put an 'Attachment' column in your "
                               "spreadsheet with file names from the attachments folder "
                               f"({self.main.settings.folder('attachments_dir')}).")

    def refresh_recipients(self):
        cur = self.c_preview.currentIndex()
        self.c_preview.blockSignals(True)
        self.c_preview.clear()
        recs = self.main.recipients
        if not recs:
            self.c_preview.addItem("Sample recipient (no recipients loaded)", -1)
        for i, r in enumerate(recs[:500]):
            mark = "" if r.email_valid else "  [no valid email]"
            self.c_preview.addItem(f"{i + 1}. {r.name or '(no name)'} - {r.email or '-'}{mark}", i)
        self.c_preview.setCurrentIndex(cur if 0 <= cur < self.c_preview.count() else 0)
        self.c_preview.blockSignals(False)
        self.update_preview()

    def preview_recipient(self) -> Recipient:
        idx = self.c_preview.currentData()
        recs = self.main.recipients
        if idx is None or idx < 0 or idx >= len(recs):
            return Recipient(raw="+919876543210", name="Asha", var1="Room 12", var2="Monday",
                             e164="+919876543210", valid=True, email="asha@example.com",
                             email_valid=True)
        return recs[idx]

    def _changed(self):
        unk = unknown_tags(self.e_subject.text() + " " + self.body.toPlainText(),
                           self.main.known_tags())
        self.l_warn.setText("Unknown tag: " + ", ".join("{" + u + "}" for u in unk) if unk else "")
        self.update_preview()
        self.changed.emit()

    def update_preview(self):
        rec = self.preview_recipient()
        tpl = self.template()
        self.l_psubj.setText("<b>Subject:</b> " + htmlmod.escape(render_message(tpl.subject, rec)))
        if tpl.body_html:
            self.preview.setHtml(render_message(tpl.body_html, rec, html_escape=True))
        else:
            self.preview.setPlainText(render_message(tpl.body_text, rec))
        if tpl.attachments or rec.attachment:
            names = [Path(p).name for p in tpl.attachments] + ([rec.attachment] if rec.attachment else [])
            self.preview.append("\n[Attachments: " + ", ".join(names) + "]")
