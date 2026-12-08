"""Unit/functional tests: contacts, settings, queue manager, channels."""
import csv
import threading
import time

import pytest

import config
from contacts import (csv_safe, load_recipients, make_recipient, normalize_email,
                      normalize_phone, render_message, unknown_tags, available_tags)
from queue_manager import Callbacks, Channel, QueueManager, RecipientFailure, RunState


# ------------------------------------------------------------------ contacts
@pytest.mark.parametrize("raw,ok", [("+91 98765 43210", True), ("9876543210", True),
                                    ("919876543210", True), ("0091 9876543210", True),
                                    ("12345", False), ("abc", False), ("", False),
                                    (9.19876543210e11, True)])
def test_phone(raw, ok):
    assert (normalize_phone(raw, "IN")[1] == "") is ok


@pytest.mark.parametrize("raw,ok", [("a@b.co", True), ("First.Last+tag@Example.ORG", True),
                                    ("user@অসম.ভারত", True), ("bad@", False), ("@x.com", False),
                                    ("a b@c.com", False), ("a@b@c.com", False),
                                    ("x@y.com\r\nBcc: z@q.com", False), ("a..b@c.com", False),
                                    ("a@" + "b" * 260 + ".com", False)])
def test_email(raw, ok):
    assert (normalize_email(raw)[1] == "") is ok


def test_import_xlsx_custom_columns(tmp_path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["E-mail", "Name", "VER1", "Var2", "Room No.", "Attachment"])
    ws.append(["asha@example.com", "Asha", "A", "B", 12, "a.pdf"])
    ws.append(["broken", "X", None, None, None, None])
    ws.append([None, None, None, None, None, None])
    p = tmp_path / "অসম list & co.xlsx"
    wb.save(p)
    recs, warn = load_recipients(p)
    assert len(recs) == 2 and not warn
    a = recs[0]
    assert a.email_valid and a.var1 == "A" and a.fields["room_no"] == "12" and a.attachment == "a.pdf"
    assert not recs[1].email_valid
    tags = available_tags(recs)
    assert "room_no" in tags
    assert render_message("Hi {name}, room {Room_No}, {Var9|n/a}", a) == "Hi Asha, room 12, {Var9|n/a}"
    assert unknown_tags("{Room_No} {Nope}", tags) == ["Nope"]


def test_import_csv_semicolon_no_header(tmp_path):
    p = tmp_path / "list.csv"
    p.write_text("a@x.org;Ann;1;2\nb@y.org;Bob;3;4\n", encoding="utf-8")
    recs, warn = load_recipients(p)
    assert [r.email for r in recs] == ["a@x.org", "b@y.org"] and "Email" in warn[0]


@pytest.mark.parametrize("content", [b"", b"\xff\xfe\x00garbage", b"PK\x03\x04corrupt"])
def test_import_bad_files(tmp_path, content):
    p = tmp_path / ("bad.xlsx" if content.startswith(b"PK") else "bad.csv")
    p.write_bytes(content)
    try:
        recs, _ = load_recipients(p)
    except ValueError:
        return                                   # rejected with a clear message
    assert all(not r.valid and not r.email_valid for r in recs)   # or loaded as invalid rows


def test_import_wrong_type(tmp_path):
    p = tmp_path / "x.txt"
    p.write_text("x")
    with pytest.raises(ValueError, match="Unsupported"):
        load_recipients(p)


def test_csv_safe():
    assert csv_safe("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert csv_safe("+919876543210") == "+919876543210"
    assert csv_safe("@SUM(A1)") == "'@SUM(A1)"
    assert csv_safe("normal") == "normal"


# ------------------------------------------------------------------ settings
def test_settings_roundtrip_and_bad_types(tmp_path):
    p = tmp_path / "s.json"
    p.write_text('{"delay_min": "20", "theme": "dark", "unknown": 1, "show_info_icons": 1}')
    s = config.Settings(p)
    assert s.get("delay_min") == 8 and s.get("theme") == "dark"
    assert s.get("show_info_icons") is True          # int rejected for a bool setting
    s.set("delay_min", 12)
    assert config.Settings(p).get("delay_min") == 12
    with pytest.raises(KeyError):
        s.set("nope", 1)
    p.write_text("{corrupt")
    assert config.Settings(p).get("theme") == "system"


# ------------------------------------------------------------------ queue
class FakeSettings(dict):
    def get(self, k, d=None):
        return super().get(k, config.DEFAULT_SETTINGS.get(k, d))


class FakeChannel(Channel):
    name = "Fake"
    settings_prefix = "email_"
    per_hour_key = "email_per_hour"

    def __init__(self, fail_tech_for=(), ready=True):
        self.sent, self.fail_tech_for, self._ready = [], set(fail_tech_for), ready
        self.began = self.ended = False

    def ready(self): return self._ready
    def key(self, r): return r.email
    def check(self, r): return "" if r.email_valid else "Invalid email"
    def summary(self, r): return render_message("Hi {Name}", r)
    def address(self, r): return r.email
    def begin(self): self.began = True
    def end(self): self.ended = True

    def send(self, r, timeout):
        if r.email.startswith("fail"):
            raise RecipientFailure("refused")
        if r.email in self.fail_tech_for:
            raise RuntimeError("connection lost")
        self.sent.append(r.email)
        return "Sent"


def fast_settings(**kw):
    s = FakeSettings(email_delay_min=0, email_delay_max=0, email_batch_size=0,
                     email_timeout=5, auto_pause_failures=2, skip_duplicates=True, email_per_hour=0)
    s.update(kw)
    return s


def run(q, ch, recs, timeout=10):
    q.start(ch, recs)
    q.join(timeout)
    assert not q.busy


def test_queue_basic_and_report(tmp_path):
    recs = [make_recipient(email=e, name=n) for e, n in
            [("a@x.org", "=cmd|' /C calc'!A0"), ("bad", "B"), ("a@x.org", "dupe"),
             ("fail@x.org", "F"), ("c@x.org", "C")]]
    states = []
    q = QueueManager(fast_settings(), Callbacks(on_state=lambda s, i: states.append(s)))
    ch = FakeChannel()
    run(q, ch, recs)
    assert ch.sent == ["a@x.org", "c@x.org"] and ch.began and ch.ended
    assert (q.counts.sent, q.counts.failed, q.counts.skipped) == (2, 1, 2)
    assert states[-1] == RunState.FINISHED
    out = q.export_report(tmp_path / "r.csv")
    rows = list(csv.reader(open(out, encoding="utf-8-sig")))
    assert rows[1][4].startswith("'=")                 # formula injection neutralised
    assert rows[2][7] == "Skipped" and "Invalid" in rows[2][8]


def test_queue_auto_pause_on_technical_failures_then_stop():
    recs = [make_recipient(email=f"t{i}@x.org") for i in range(5)]
    q = QueueManager(fast_settings(), Callbacks())
    ch = FakeChannel(fail_tech_for={"t0@x.org", "t1@x.org"})
    q.start(ch, recs)
    deadline = time.time() + 5
    while q.state != RunState.PAUSED and time.time() < deadline:
        time.sleep(0.05)
    assert q.state == RunState.PAUSED
    q.stop()
    q.join(5)
    assert q.counts.failed == 2 and q.counts.skipped == 3 and ch.sent == []


def test_queue_not_ready_pauses_and_resume_continues():
    recs = [make_recipient(email=f"r{i}@x.org") for i in range(3)]
    q = QueueManager(fast_settings(), Callbacks())
    ch = FakeChannel(ready=False)
    q.start(ch, recs)
    time.sleep(0.5)
    assert q.state == RunState.PAUSED and ch.sent == []
    ch._ready = True
    q.resume()
    q.join(5)
    assert ch.sent == [r.email for r in recs]


def test_queue_hourly_cap_and_delays():
    """Virtual clock: 3 per hour cap, 5 recipients -> sends 3, then waits ~1h."""
    now = [0.0]
    waits = []
    s = fast_settings(email_per_hour=3, email_delay_min=2, email_delay_max=2)
    q = QueueManager(s, Callbacks(on_wait=lambda sec, why: waits.append((sec, why))),
                     clock=lambda: now[0], sleeper=lambda t: now.__setitem__(0, now[0] + t))
    ch = FakeChannel()
    run(q, ch, [make_recipient(email=f"h{i}@x.org") for i in range(5)])
    assert len(ch.sent) == 5
    assert any("Hourly limit" in why for _, why in waits)
    assert now[0] >= 3600


def test_queue_pause_freezes_countdown():
    s = fast_settings(email_delay_min=1.0, email_delay_max=1.0)
    q = QueueManager(s, Callbacks())
    ch = FakeChannel()
    q.start(ch, [make_recipient(email=f"p{i}@x.org") for i in range(2)])
    time.sleep(0.3)
    q.pause()
    time.sleep(1.5)
    assert len(ch.sent) == 1          # second message did not go during the pause
    q.resume()
    q.join(5)
    assert len(ch.sent) == 2


def test_queue_refuses_parallel_runs():
    q = QueueManager(fast_settings(email_delay_min=1, email_delay_max=1), Callbacks())
    q.start(FakeChannel(), [make_recipient(email=f"z{i}@x.org") for i in range(3)])
    with pytest.raises(RuntimeError):
        q.start(FakeChannel(), [])
    q.stop()
    q.join(5)


def test_email_channel_with_failing_begin():
    from channels import EmailChannel
    from email_engine import EmailAccount, EmailError, EmailTemplate

    class FailingSession:
        attempts = 0

        def __init__(self, acc, timeout):
            pass

        def connect(self):
            FailingSession.attempts += 1
            if FailingSession.attempts < 3:
                raise EmailError("Sign-in was refused")

        def send(self, msg, rcpts):
            return "Sent"

        def close(self):
            pass
    acc = EmailAccount(email="me@x.org", smtp_host="smtp.x.org", smtp_port=465,
                       smtp_security="ssl", password="p")
    ch = EmailChannel(acc, EmailTemplate(subject="Hi {Name}", body_text="Body"),
                      session_factory=FailingSession)
    q = QueueManager(fast_settings(), Callbacks())
    q.start(ch, [make_recipient(email="a@y.org", name="A")])
    time.sleep(0.6)
    assert q.state == RunState.PAUSED            # begin failed -> paused with reason
    q.resume()                                   # ready() retries: attempt 2 fails -> pause
    time.sleep(0.6)
    q.resume()                                   # attempt 3 succeeds
    q.join(5)
    assert q.counts.sent == 1


def test_threads_cleaned_up():
    before = threading.active_count()
    q = QueueManager(fast_settings(), Callbacks())
    run(q, FakeChannel(), [make_recipient(email="a@b.org")])
    assert threading.active_count() <= before
