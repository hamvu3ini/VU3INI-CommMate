"""Functional UI tests: the real windows driven with simulated clicks and typing."""
import csv
import ssl
import sys
import time
from email import message_from_bytes as _mfb
from email import policy as _policy


def message_from_bytes(b):
    return _mfb(b, policy=_policy.default)
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox

from conftest import CERTS

app = QApplication.instance() or QApplication(sys.argv)

import config  # noqa: E402
import email_engine as ee  # noqa: E402
import main  # noqa: E402
import splash  # noqa: E402
import updater  # noqa: E402
from auth import AuthManager  # noqa: E402
from infotips import InfoIcon  # noqa: E402
from queue_manager import RunState  # noqa: E402
from test_email import Handler, authenticator, free_port, server_ctx, USER, PASSWORD  # noqa: E402


def pump(sec=0.2):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def wait_for(cond, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def yes(monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    shown = []
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name,
                            lambda *a, _n=name, **k: shown.append((_n, a[2] if len(a) > 2 else "")))
    return shown


@pytest.fixture
def win(tmp_path, monkeypatch, yes):
    monkeypatch.setattr(config, "DEFAULT_REPORTS_DIR", tmp_path / "reports")
    s = config.Settings(tmp_path / "settings.json")
    s.set("reports_dir", str(tmp_path / "reports"))
    a = AuthManager(tmp_path / "auth.json")
    a.set_initial_password("Secret123")
    monkeypatch.setattr(main, "AccountStore", lambda: ee.AccountStore(tmp_path / "acc.json"))
    w = main.MainWindow(s, a, main.load_logo(), main.IdleWatcher())
    w.show()
    pump(0.2)
    yield w
    w.queue.stop()
    w.queue.join(5)
    w._force_close = True
    w.close()


# ------------------------------------------------------------------ splash + login
def test_terms_requires_scroll_and_tick(tmp_path, monkeypatch):
    monkeypatch.setattr(splash, "ACCEPTANCE_FILE", tmp_path / "terms.json")
    t = splash.TermsSplash(main.load_logo())
    t.show()
    pump()
    QTest.mouseClick(t.agree_btn, Qt.MouseButton.LeftButton)
    assert t.result() == 0 and not t.check.isEnabled()
    QTest.mouseClick(t.terms.viewport(), Qt.MouseButton.LeftButton)
    QTest.keyClick(t.terms, Qt.Key.Key_End, Qt.KeyboardModifier.ControlModifier)
    pump()
    QTest.mouseClick(t.check, Qt.MouseButton.LeftButton, pos=QPoint(8, t.check.height() // 2))
    QTest.mouseClick(t.agree_btn, Qt.MouseButton.LeftButton)
    assert t.result() == QDialog.DialogCode.Accepted and splash.has_accepted_current()
    t2 = splash.TermsSplash(main.load_logo())
    assert t2.agree_btn.text() == "OK" and not t2.first_time
    QTest.keyClick(t2, Qt.Key.Key_Escape)
    assert t2.result() == QDialog.DialogCode.Rejected       # Decline/Esc refuses


def test_credits_only_close_with_ok():
    c = splash.CreditsSplash(main.load_logo())
    c.show()
    pump()
    QTest.keyClick(c, Qt.Key.Key_Escape)
    c.close()
    pump()
    assert c.isVisible()
    QTest.mouseClick(c.ok_btn, Qt.MouseButton.LeftButton)
    assert c.result() == QDialog.DialogCode.Accepted
    assert c.width() > 400                                    # ~5 x 3.6 inch at 96 dpi


def test_terms_is_four_by_three_inches():
    t = splash.TermsSplash(main.load_logo())
    t.show()
    pump()
    dpi = app.primaryScreen().logicalDotsPerInch()
    assert abs(t.card.width() - 4 * dpi) <= 4 and abs(t.card.height() - 3 * dpi) <= 4


def test_login_create_and_lockout(tmp_path):
    a = AuthManager(tmp_path / "auth.json")
    d = main.LoginDialog(a, main.load_logo())
    d.show()
    QTest.keyClicks(d.pw, "short")
    assert "Needs" in d.hint.text()
    d.pw.clear()
    QTest.keyClicks(d.pw, "Secret123")
    QTest.keyClicks(d.confirm, "Secret123")
    QTest.mouseClick(d.ok_btn, Qt.MouseButton.LeftButton)
    assert d.result() == QDialog.DialogCode.Accepted
    d2 = main.LoginDialog(a, main.load_logo())
    d2.show()
    for _ in range(5):
        d2.pw.setText("wrong")
        QTest.mouseClick(d2.ok_btn, Qt.MouseButton.LeftButton)
    assert "Try again" in d2.error.text() and not d2.ok_btn.isEnabled()


# ------------------------------------------------------------------ main window basics
def test_window_title_menus_and_info_icons(win):
    assert win.windowTitle().startswith("VU3INI CommMate")
    menus = [a.text() for a in win.menuBar().actions()]
    assert menus == ["&File", "&Tools", "&Help"]
    icons = win.findChildren(InfoIcon)
    assert len(icons) > 50 and all(i.help_text.strip() for i in icons)
    from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QComboBox, QLineEdit,
                                   QPlainTextEdit, QTextEdit, QWidget)
    kinds = (QAbstractButton, QComboBox, QAbstractSpinBox, QLineEdit, QPlainTextEdit, QTextEdit)
    for dlg in (win, main.PreferencesDialog(win.settings, win, win)):
        missing = [x for x in dlg.findChildren(QWidget) if isinstance(x, kinds)
                   and x.window() is dlg and x.isVisibleTo(dlg) and not x.property("infoAttached")
                   and not x.objectName().startswith("qt_")
                   and not (x.parentWidget() and x.parentWidget().property("infoAttached"))
                   and not (x.parentWidget() and x.parentWidget().parentWidget()
                            and x.parentWidget().parentWidget().property("infoAttached"))]
        assert missing == [], [type(m).__name__ + ":" + getattr(m, "text", lambda: "")() for m in missing]
    help_menu = win.menuBar().actions()[2].menu()
    assert any("About" in a.text() and a.toolTip() for a in help_menu.actions())


def test_add_recipients_by_typing(win):
    win.tabs.setCurrentIndex(1)
    QTest.keyClicks(win.in_phone, "98765 43210")
    QTest.keyClicks(win.in_email, "asha@example.com")
    QTest.keyClicks(win.in_name, "Asha")
    QTest.keyClick(win.in_name, Qt.Key.Key_Return)
    QTest.keyClicks(win.in_email, "only.email@example.org")
    QTest.mouseClick(win.add_btn, Qt.MouseButton.LeftButton)
    assert len(win.recipients) == 2
    assert win.recipients[0].e164 == "+919876543210" and win.recipients[1].email_valid
    assert win.rec_table.rowCount() == 2 and "1 with WhatsApp number" in win.rec_summary.text()


def test_import_xlsx_and_edit_cell(win, tmp_path, monkeypatch):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Phone", "Email", "Name", "Var1", "Var2", "Var3"])
    ws.append([919876543210, "a@x.org", "Asha", "R1", "Mon", "10am"])
    ws.append(["bad", "bad", "X", "", "", ""])
    f = tmp_path / "list.xlsx"
    wb.save(f)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(f), ""))
    win._import_file()
    assert wait_for(lambda: len(win.recipients) == 2, 10)       # read in the background
    assert "var3" in win.known_tags()
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"PK\x03\x04 not really excel")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(bad), ""))
    win._import_file()
    pump(1)
    assert len(win.recipients) == 2                               # failure leaves list alone
    win._remove_invalid()
    assert len(win.recipients) == 1
    item = win.rec_table.item(0, win.COL_EMAIL)
    item.setText("new@x.org")
    assert win.recipients[0].email == "new@x.org" and win.recipients[0].fields["var3"] == "10am"


def test_paste_recipients(win, monkeypatch):
    monkeypatch.setattr(QInputDialog, "getMultiLineText",
                        lambda *a, **k: ("+919876543210, A, 1, 2\nb@y.org\tB\tx\ty\n\n", True))
    win._paste_numbers()
    assert len(win.recipients) == 2 and win.recipients[1].email == "b@y.org"


def test_unknown_tag_blocks_start(win, yes):
    win.recipients = [main.make_recipient(email="a@x.org", name="A")]
    win._reload_rec_table()
    win.email_account = ee.EmailAccount(email="me@x.org", smtp_host="smtp.x.org", smtp_port=465,
                                        smtp_security="ssl", password="p")
    win.email_tab.e_subject.setText("Hi {Nmae}")
    win.email_tab.body.setPlainText("Body")
    win.r_em.setChecked(True)
    QTest.mouseClick(win.start_btn, Qt.MouseButton.LeftButton)
    assert not win.queue.busy and any("Unknown merge tags" in m for _, m in yes)


# ------------------------------------------------------------------ email end to end
@pytest.fixture
def smtp_server(monkeypatch):
    from aiosmtpd.controller import Controller
    monkeypatch.setattr(ee.EmailSession, "_ctx",
                        staticmethod(lambda: ssl.create_default_context(cafile=str(CERTS / "ca.pem"))))
    h = Handler()
    port = free_port()
    c = Controller(h, hostname="localhost", port=port, tls_context=server_ctx(),
                   require_starttls=True, authenticator=authenticator, auth_require_tls=True)
    c.start()
    yield port, h
    c.stop()


def test_email_dispatch_end_to_end(win, smtp_server, tmp_path):
    port, h = smtp_server
    s = win.settings
    for k, v in (("email_delay_min", 1), ("email_delay_max", 1), ("email_per_hour", 0)):
        s.set(k, v)
    att = tmp_path / "att"
    att.mkdir()
    (att / "রিপোর্ট & notes.pdf").write_bytes(b"%PDF-1.4 x")
    s.set("attachments_dir", str(att))
    win.email_account = ee.EmailAccount(email=USER, display_name="Sasanka", smtp_host="localhost",
                                        smtp_port=port, smtp_security="starttls", username=USER,
                                        password=PASSWORD)
    win.recipients = [main.make_recipient(email="asha@example.com", name="Asha", var1="R12"),
                      main.make_recipient(email="reject@example.com", name="Nope"),
                      main.make_recipient(email="asha@example.com", name="Dupe"),
                      main.make_recipient(email="rahul@example.org", name="<b>Rahul</b>",
                                          attachment="রিপোর্ট & notes.pdf"),
                      main.make_recipient("+919876543210", name="Phone only")]
    win._reload_rec_table()
    win.email_tab.e_subject.setText("Hello {Name}")
    win.email_tab.body.setHtml("<p>Dear <b>{Name}</b>, room {Var1|n/a}</p>")
    win.tabs.setCurrentIndex(4)
    QTest.mouseClick(win.r_em, Qt.MouseButton.LeftButton)
    assert win.r_em.isChecked()
    QTest.mouseClick(win.start_btn, Qt.MouseButton.LeftButton)
    assert win.queue.busy
    assert wait_for(lambda: win.queue.state == RunState.FINISHED, 40)
    pump(0.3)
    assert len(h.messages) == 2                                     # one per valid recipient
    tos = [m[1] for m in h.messages]
    assert tos == [["asha@example.com"], ["rahul@example.org"]]
    second = message_from_bytes(h.messages[1][2])
    assert any(p.get_filename() == "রিপোর্ট & notes.pdf" for p in second.iter_attachments())
    html = second.get_body(("html",)).get_content()
    assert "&lt;b&gt;Rahul&lt;/b&gt;" in html
    statuses = [win.del_table.item(i, win.D_STATUS).text() for i in range(5)]
    assert statuses == ["Sent", "Failed", "Skipped", "Sent", "Skipped"]
    reports = list((tmp_path / "reports").glob("email_report_*.csv"))
    assert len(reports) == 1
    rows = list(csv.reader(open(reports[0], encoding="utf-8-sig")))
    assert rows[0][2] == "Channel" and rows[1][7] == "Sent"
    assert win.start_btn.isEnabled() and not win.stop_btn.isEnabled()


def test_email_pause_and_stop_buttons(win, smtp_server):
    port, h = smtp_server
    win.settings.set("email_delay_min", 2)
    win.settings.set("email_delay_max", 2)
    win.email_account = ee.EmailAccount(email=USER, smtp_host="localhost", smtp_port=port,
                                        smtp_security="starttls", username=USER, password=PASSWORD)
    win.recipients = [main.make_recipient(email=f"p{i}@example.com", name=f"P{i}") for i in range(5)]
    win._reload_rec_table()
    win.email_tab.e_subject.setText("Hi {Name}")
    win.email_tab.body.setPlainText("Text body")
    win.r_em.setChecked(True)
    QTest.mouseClick(win.start_btn, Qt.MouseButton.LeftButton)
    assert wait_for(lambda: len(h.messages) == 1, 15)
    QTest.mouseClick(win.pause_btn, Qt.MouseButton.LeftButton)
    assert wait_for(lambda: win.pause_btn.text() == "Resume", 5)
    pump(3)
    assert len(h.messages) == 1
    QTest.mouseClick(win.pause_btn, Qt.MouseButton.LeftButton)
    assert wait_for(lambda: len(h.messages) == 2, 10)
    QTest.mouseClick(win.stop_btn, Qt.MouseButton.LeftButton)
    assert wait_for(lambda: win.queue.state == RunState.FINISHED, 15)
    assert win.queue.counts.skipped == 3 and win.queue.counts.sent == 2


def test_wrong_password_pauses_run(win, smtp_server, monkeypatch):
    port, h = smtp_server
    import smtplib
    monkeypatch.setattr(smtplib.SMTP, "login",
                        lambda *a, **k: (_ for _ in ()).throw(smtplib.SMTPAuthenticationError(535, b"bad")))
    win.email_account = ee.EmailAccount(email=USER, smtp_host="localhost", smtp_port=port,
                                        smtp_security="starttls", username=USER, password="x")
    win.recipients = [main.make_recipient(email="a@example.com")]
    win._reload_rec_table()
    win.email_tab.e_subject.setText("S")
    win.email_tab.body.setPlainText("B")
    win.r_em.setChecked(True)
    QTest.mouseClick(win.start_btn, Qt.MouseButton.LeftButton)
    assert wait_for(lambda: "Sign-in was refused" in win.run_label.text(), 10), win.run_label.text()
    assert win.queue.state == RunState.PAUSED and win.pause_btn.text() == "Resume"
    QTest.mouseClick(win.stop_btn, Qt.MouseButton.LeftButton)
    assert wait_for(lambda: win.queue.state == RunState.FINISHED, 10)
    assert h.messages == []


def test_send_test_email(win, smtp_server, yes):
    port, h = smtp_server
    win.email_account = ee.EmailAccount(email=USER, smtp_host="localhost", smtp_port=port,
                                        smtp_security="starttls", username=USER, password=PASSWORD)
    win.email_tab.e_subject.setText("Hi {Name}")
    win.email_tab.body.setPlainText("Body")
    QTest.mouseClick(win.email_tab.b_test, Qt.MouseButton.LeftButton)
    assert wait_for(lambda: len(h.messages) == 1, 10)
    m = message_from_bytes(h.messages[0][2])
    assert m["Subject"] == "[TEST] Hi Asha" and h.messages[0][1] == [USER]


def test_account_dialog_manual_validation_and_test(win, smtp_server, monkeypatch):
    port, _ = smtp_server
    from email_ui import EmailAccountDialog
    d = EmailAccountDialog(win.email_account, win.account_store, win)
    d.show()
    QTest.mouseClick(d.r_manual, Qt.MouseButton.LeftButton)
    QTest.keyClicks(d.e_email, USER)
    d.e_host.setText("localhost")
    d.s_port.setValue(port)
    d.c_sec.setCurrentIndex(d.c_sec.findData("starttls"))
    d.s_port.setValue(port)
    QTest.keyClicks(d.e_pass, PASSWORD)
    QTest.mouseClick(d.b_test, Qt.MouseButton.LeftButton)
    assert wait_for(lambda: "Success" in d.l_status.text(), 15), d.l_status.text()
    d.e_host.setText("bad host name!")
    QTest.mouseClick(d.b_test, Qt.MouseButton.LeftButton)
    assert "valid outgoing" in d.l_status.text()
    d.close()


def test_preferences_apply_and_defaults(win):
    d = main.PreferencesDialog(win.settings, win, win)
    d.applied.connect(win.apply_preferences)        # as show_prefs() wires it
    d.show()
    for key, w, scale in d.bound:
        if key == "accent":
            w.set_color("#3366cc")
        if key == "theme":
            w.setCurrentIndex(w.findData("dark"))
        if key == "email_per_hour":
            w.setValue(42)
    assert d.apply()
    assert win.settings.get("accent") == "#3366cc" and win.settings.get("theme") == "dark"
    assert "#3366cc" in app.styleSheet() and win.settings.get("email_per_hour") == 42
    d.nav.setCurrentRow(6)
    d._defaults_page()
    assert d.apply() and win.settings.get("email_per_hour") == 60
    for key, w, scale in d.bound:
        if key == "delay_min":
            w.setValue(50)
        if key == "delay_max":
            w.setValue(10)
    assert d.apply() is False                                # longest < shortest refused
    d.close()


def test_help_search_and_about(win, monkeypatch):
    win.show_help("email")
    hd = win._help
    assert hd.toc.count() >= 15
    hd.find.setText("app password")
    n = hd._highlight(move=True)
    assert n >= 3 and "found" in hd.count.text()
    seen = []
    monkeypatch.setattr(QDialog, "exec", lambda self: seen.append(self) or 1)
    win.show_about()
    texts = " ".join(lbl.text() for lbl in seen[0].findChildren(main.QLabel))
    assert "hamvu3ini@gmail.com" in texts and "Sasanka Boruah" in texts


def test_update_check_variants(monkeypatch):
    import io
    import json
    import urllib.error

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener_for(payload):
        return lambda req: Resp(json.dumps(payload).encode())
    r = updater.check("1.0.0", opener=opener_for({"tag_name": "v1.2.0",
                                                  "html_url": "https://github.com/x/y/releases/1"}))
    assert r["newer"] and r["latest"] == "v1.2.0"
    r = updater.check("1.2.0", opener=opener_for({"tag_name": "v1.2.0",
                                                  "html_url": "https://evil.example/x"}))
    assert not r["newer"] and r["url"].startswith("https://github.com/")

    def http404(req):
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
    with pytest.raises(updater.UpdateError, match="No published release"):
        updater.check(opener=http404)

    def offline(req):
        raise urllib.error.URLError("down")
    with pytest.raises(updater.UpdateError, match="No internet"):
        updater.check(opener=offline)
    with pytest.raises(updater.UpdateError):
        updater.check(repo="../../etc")


def test_auto_lock(win, monkeypatch):
    calls = []
    monkeypatch.setattr(main.LoginDialog, "exec", lambda self: calls.append(1) or QDialog.DialogCode.Accepted)
    win.settings.set("auto_lock_minutes", 1)
    win.idle.last = time.monotonic() - 120
    win._auto_lock_tick()
    assert calls and win.isVisible()


def test_whatsapp_start_blocked_when_not_connected(win, yes):
    win.recipients = [main.make_recipient("+919876543210", "A")]
    win._reload_rec_table()
    win.msg_edit.setPlainText("Hi")
    win.r_wa.setChecked(True)
    QTest.mouseClick(win.start_btn, Qt.MouseButton.LeftButton)
    assert not win.queue.busy and any("not connected" in m for _, m in yes)


def test_report_name_is_safe(win):
    win.settings.set("report_name_pattern", '..\\..\\x:{channel}<>|?*')
    name = win._report_name()
    assert "\\" not in name and ":" not in name and "<" not in name and name.endswith(".csv")
