"""Functional tests of the email engine against a real local SMTP server (aiosmtpd)."""
import base64
import socket
import ssl
import time
from email import message_from_bytes

import pytest
from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult, SMTP as AioSMTP

from conftest import CERTS
import email_engine as ee
from contacts import make_recipient

USER, PASSWORD, TOKEN = "me@example.com", "s3cret-pass", "tok-123"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Handler:
    def __init__(self):
        self.messages = []

    async def handle_RCPT(self, server, session, envelope, address, rcpt_options):
        if address.startswith("reject"):
            return "550 5.1.1 No such user"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, server, session, envelope):
        self.messages.append((envelope.mail_from, list(envelope.rcpt_tos), envelope.content))
        return "250 Message accepted"

    async def auth_XOAUTH2(self, server, args):
        raw = args[1] if len(args) > 1 else await server.challenge_auth("")
        if isinstance(raw, str):
            raw = raw.encode()
        decoded = base64.b64decode(raw).decode()
        ok = decoded == f"user={USER}\x01auth=Bearer {TOKEN}\x01\x01"
        return AuthResult(success=ok, handled=False)


def authenticator(server, session, envelope, mechanism, auth_data):
    ok = auth_data.login.decode() == USER and auth_data.password.decode() == PASSWORD
    return AuthResult(success=ok)


def server_ctx():
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(CERTS / "server.pem", CERTS / "server.key")
    return ctx


@pytest.fixture(autouse=True)
def trust_test_ca(monkeypatch):
    monkeypatch.setattr(ee.EmailSession, "_ctx",
                        staticmethod(lambda: ssl.create_default_context(cafile=str(CERTS / "ca.pem"))))


@pytest.fixture(params=["ssl", "starttls"])
def server(request):
    handler = Handler()
    port = free_port()
    mode = request.param
    if mode == "ssl":
        c = Controller(handler, hostname="localhost", port=port, ssl_context=server_ctx(),
                       authenticator=authenticator, auth_require_tls=False)
    else:
        c = Controller(handler, hostname="localhost", port=port, tls_context=server_ctx(),
                       require_starttls=True, authenticator=authenticator, auth_require_tls=True)
    c.start()
    yield mode, port, handler
    c.stop()


def account(mode, port, **kw):
    acc = ee.EmailAccount(email=USER, display_name="Sasanka B", smtp_host="localhost",
                          smtp_port=port, smtp_security=mode, username=USER, password=PASSWORD)
    for k, v in kw.items():
        setattr(acc, k, v)
    return acc


def tpl(**kw):
    t = ee.EmailTemplate(subject="Hello {Name}", body_text="Dear {Name|friend},\nRoom {Var1}.",
                         body_html="<p>Dear <b>{Name}</b>, room {Var1}</p>")
    for k, v in kw.items():
        setattr(t, k, v)
    return t


def test_send_individual_messages(server):
    mode, port, h = server
    s = ee.EmailSession(account(mode, port), timeout=10)
    for i, name in enumerate(["Asha", "<script>x</script>", "অসম"]):
        rec = make_recipient(email=f"user{i}@example.org", name=name, var1="12")
        msg, rcpts = ee.build_message(s.acc, tpl(), rec)
        assert s.send(msg, rcpts).startswith("Sent")
    s.close()
    assert len(h.messages) == 3
    for i, (frm, tos, content) in enumerate(h.messages):
        assert frm == USER and tos == [f"user{i}@example.org"]        # one recipient each
        m = message_from_bytes(content)
        assert m["To"].endswith(f"<user{i}@example.org>")
        assert m.is_multipart()                                        # text + html
    html = message_from_bytes(h.messages[1][2]).get_payload()[1].get_payload(decode=True).decode()
    assert "&lt;script&gt;" in html and "<script>" not in html         # values escaped in HTML
    subj = message_from_bytes(h.messages[2][2])["Subject"]
    from email.header import decode_header, make_header
    assert str(make_header(decode_header(subj))) == "Hello অসম"


def test_wrong_password_is_account_error(server, monkeypatch):
    mode, port, _ = server
    s = ee.EmailSession(account(mode, port, password="wrong"), timeout=3)
    # aiosmtpd drops the connection on a bad password instead of answering 535
    with pytest.raises(ee.EmailError, match="closed the connection during sign-in"):
        s.connect()
    import smtplib

    def refuse(self, user, pw, **kw):
        raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Bad credentials")
    monkeypatch.setattr(smtplib.SMTP, "login", refuse)
    with pytest.raises(ee.EmailError, match="Sign-in was refused.*535"):
        ee.EmailSession(account(mode, port, password="wrong"), timeout=5).connect()


def test_refused_recipient_is_recipient_error(server):
    mode, port, _ = server
    s = ee.EmailSession(account(mode, port), timeout=10)
    msg, rcpts = ee.build_message(s.acc, tpl(), make_recipient(email="reject@example.org"))
    with pytest.raises(ee.EmailRecipientError, match="550"):
        s.send(msg, rcpts)
    # the session is still usable afterwards
    msg, rcpts = ee.build_message(s.acc, tpl(), make_recipient(email="ok@example.org"))
    assert s.send(msg, rcpts).startswith("Sent")
    s.close()


def test_reconnects_after_drop(server):
    mode, port, h = server
    s = ee.EmailSession(account(mode, port), timeout=10)
    s.connect()
    s.smtp.sock.close()                                # simulate a dropped connection
    msg, rcpts = ee.build_message(s.acc, tpl(), make_recipient(email="a@example.org"))
    assert s.send(msg, rcpts).startswith("Sent")
    s.close()


def test_xoauth2_microsoft(server, monkeypatch):
    mode, port, h = server
    acc = account(mode, port, auth="microsoft", ms_client_id="0" * 8 + "-0000-0000-0000-" + "0" * 12,
                  ms_access_token=TOKEN, ms_token_expiry=time.time() + 600, password="")
    s = ee.EmailSession(acc, timeout=10)
    msg, rcpts = ee.build_message(acc, tpl(), make_recipient(email="x@example.org"))
    assert s.send(msg, rcpts).startswith("Sent")
    s.close()


def test_certificate_is_verified(server, monkeypatch):
    mode, port, _ = server
    monkeypatch.setattr(ee.EmailSession, "_ctx", staticmethod(ssl.create_default_context))
    s = ee.EmailSession(account(mode, port), timeout=10)
    with pytest.raises(ee.EmailError, match="certificate"):
        s.connect()


def test_no_plaintext_password():
    acc = account("none", 25)
    assert any("encrypted connection" in p for p in acc.problems())


def test_connection_refused_message():
    s = ee.EmailSession(account("ssl", free_port()), timeout=3)
    with pytest.raises(ee.EmailError, match="Could not connect"):
        s.connect()


def test_unknown_host_message():
    s = ee.EmailSession(account("ssl", 465, smtp_host="no-such-host.invalid"), timeout=3)
    with pytest.raises(ee.EmailError, match="not found"):
        s.connect()


def test_header_injection_blocked():
    acc = account("ssl", 465)
    rec = make_recipient(email="a@example.org", name="Evil\r\nBcc: victim@x.com")
    msg, rcpts = ee.build_message(acc, tpl(subject="Hi {Name}"), rec)
    headers = msg.as_bytes().split(b"\n\n", 1)[0]
    assert b"\nBcc:" not in headers and b"\rBcc:" not in headers
    assert rcpts == ["a@example.org"]
    assert make_recipient(email="a@x.com\r\nBcc: b@y.com").email_valid is False


def test_attachment_traversal_blocked(tmp_path):
    base = tmp_path / "att"
    base.mkdir()
    (base / "ok file & অসম.pdf").write_bytes(b"%PDF-1.4 test")
    (tmp_path / "secret.txt").write_text("x")
    acc = account("ssl", 465)
    t = tpl(attachments_dir=str(base))
    msg, _ = ee.build_message(acc, t, make_recipient(email="a@b.org", attachment="ok file & অসম.pdf"))
    assert any(p.get_filename() == "ok file & অসম.pdf" for p in msg.iter_attachments())
    for bad in ("../secret.txt", "..\\..\\Windows\\win.ini", str(tmp_path / "secret.txt")):
        with pytest.raises(ee.EmailRecipientError):
            ee.build_message(acc, t, make_recipient(email="a@b.org", attachment=bad))


def test_attachment_size_cap(tmp_path):
    f = tmp_path / "big.bin"
    f.write_bytes(b"0" * (2 * 1024 * 1024))
    t = tpl(attachments=[str(f)], max_attachment_mb=1)
    with pytest.raises(ee.EmailRecipientError, match="exceed"):
        ee.build_message(account("ssl", 465), t, make_recipient(email="a@b.org"))


def test_optout_footer_and_unsubscribe():
    t = tpl(optout_footer=True, optout_text="Reply STOP")
    msg, _ = ee.build_message(account("ssl", 465), t, make_recipient(email="a@b.org", name="A"))
    assert "STOP" in msg.get_body(("plain",)).get_content()
    assert "Reply STOP" in msg.get_body(("html",)).get_content()
    assert msg["List-Unsubscribe"].startswith("<mailto:")


def test_plain_only_and_empty_body():
    t = tpl(body_html="", body_text="")
    with pytest.raises(ee.EmailRecipientError, match="empty"):
        ee.build_message(account("ssl", 465), t, make_recipient(email="a@b.org"))


def test_autodetect_builtin_and_offline():
    p, how = ee.autodetect("someone@gmail.com", online=False)
    assert p.smtp_host == "smtp.gmail.com" and p.smtp_port == 465
    p, how = ee.autodetect("x@hotmail.com", online=False)
    assert p.auth == "microsoft"
    p, how = ee.autodetect("x@rgu.example", online=False)
    assert p is None and "Manual" in how
    p, how = ee.autodetect("not-an-email", online=False)
    assert p is None


def test_http_helper_refuses_other_hosts():
    with pytest.raises(ee.EmailError):
        ee._http_get("https://evil.example.com/x", "autoconfig.thunderbird.net")
    with pytest.raises(ee.EmailError):
        ee._http_get("http://autoconfig.thunderbird.net/x", "autoconfig.thunderbird.net")


def test_account_store_never_writes_plain_password(tmp_path, monkeypatch):
    store = ee.AccountStore(tmp_path / "acc.json")
    vault = {}

    def fake_store(name, secret):
        vault[name] = secret
        return "keychain:" + name
    monkeypatch.setattr(ee.secrets_store, "store", fake_store)
    monkeypatch.setattr(ee.secrets_store, "load", lambda t: vault[t[9:]])
    monkeypatch.setattr(ee.secrets_store, "delete", lambda t: vault.pop(t[9:], None) if t else None)
    acc = account("ssl", 465)
    acc.ms_refresh_token = "refresh-xyz"
    store.save(acc)
    text = (tmp_path / "acc.json").read_text()
    assert PASSWORD not in text and "refresh-xyz" not in text
    back = store.load()
    assert back.password == PASSWORD and back.ms_refresh_token == "refresh-xyz"
    store.forget_secrets()
    assert store.load().password == "" and vault == {}
    # unticking "remember" removes the saved password
    acc.remember_password = True
    store.save(acc)
    assert any(k.endswith(":password") for k in vault)
    acc.remember_password = False
    store.save(acc)
    assert not any(k.endswith(":password") for k in vault)


def test_microsoft_device_flow(monkeypatch):
    calls = []
    answers = iter([
        {"device_code": "dc", "user_code": "ABCD", "verification_uri": "https://microsoft.com/devicelogin",
         "interval": 2, "expires_in": 60},
        {"error": "authorization_pending"},
        {"access_token": "at", "refresh_token": "rt", "expires_in": 3600},
        {"error": "invalid_grant", "error_description": "expired"},
    ])

    def fake_post(self, endpoint, data):
        calls.append((endpoint, data.get("grant_type")))
        return next(answers)
    monkeypatch.setattr(ee.MicrosoftAuth, "_post", fake_post)
    import threading
    acc = ee.EmailAccount(email=USER, auth="microsoft", ms_client_id="a" * 8 + "-aaaa-aaaa-aaaa-" + "a" * 12)
    ms = ee.MicrosoftAuth(acc)
    flow = ms.start_device_flow()
    ev = threading.Event()
    monkeypatch.setattr(ev, "wait", lambda t: False)
    ms.poll(flow, ev)
    assert acc.ms_access_token == "at" and acc.ms_refresh_token == "rt"
    assert ms.access_token() == "at"                     # cached, no call
    acc.ms_token_expiry = 0
    with pytest.raises(ee.EmailError, match="expired"):
        ms.access_token()
    assert acc.ms_refresh_token == ""


def test_imap_copy_to_sent(monkeypatch, server):
    mode, port, h = server
    appended = []

    class FakeIMAP:
        def __init__(self, *a, **k):
            pass

        def login(self, u, p):
            assert (u, p) == (USER, PASSWORD)

        def list(self):
            return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Sent) "/" "Sent Items"']

        def append(self, folder, flags, date, data):
            appended.append(folder)
            return "OK", [b""]

        def logout(self):
            pass
    monkeypatch.setattr(ee.imaplib, "IMAP4_SSL", FakeIMAP)
    acc = account(mode, port, imap_enabled=True, imap_host="localhost", imap_port=993)
    s = ee.EmailSession(acc, timeout=10)
    msg, rcpts = ee.build_message(acc, tpl(), make_recipient(email="a@example.org"))
    assert "copy saved in Sent" in s.send(msg, rcpts)
    s.close()
    assert appended == ['"Sent Items"']


def test_secrets_store_macos_keychain_path(monkeypatch):
    """Simulate macOS with a fake keyring backend."""
    import secrets_store as ss
    kept = {}

    class FakeKR:
        def set_password(self, svc, key, val):
            kept[(svc, key)] = val

        def get_password(self, svc, key):
            return kept.get((svc, key))

        def delete_password(self, svc, key):
            kept.pop((svc, key))
    monkeypatch.setattr(ss, "IS_WINDOWS", False)
    monkeypatch.setattr(ss, "IS_MAC", True)
    monkeypatch.setattr(ss, "_keyring", lambda: FakeKR())
    tok = ss.store("me@x.org:password", "pässwörd")
    assert tok == "keychain:me@x.org:password" and "pässwörd" not in tok
    assert ss.load(tok) == "pässwörd" and ss.available()
    ss.delete(tok)
    with pytest.raises(ss.SecretStoreError, match="no longer"):
        ss.load(tok)
    with pytest.raises(ss.SecretStoreError, match="saved on Windows"):
        ss.load("dpapi:AAAA")
    assert ss.backend_name() == "macOS Keychain"


def test_secrets_store_unavailable_on_linux(monkeypatch):
    import secrets_store as ss
    monkeypatch.setattr(ss, "IS_WINDOWS", False)
    monkeypatch.setattr(ss, "IS_MAC", False)
    with pytest.raises(ss.SecretStoreError):
        ss.store("x", "y")
