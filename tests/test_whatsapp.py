"""WhatsApp engine with a real Chromium against a mock WhatsApp Web page.

Also checks the compute-device logic: GPU start failure -> CPU, and a renderer
crash while on GPU -> automatic restart on CPU with the session kept.
"""
import time
import urllib.parse
from pathlib import Path

import pytest
from playwright.sync_api._generated import BrowserType

import config
import whatsapp_engine as we
from config import PAIRED_FLAG, SESSION_DIR, Settings

CHROME = Path("/opt/pw-browsers/chromium-1243/chrome-linux64/chrome")
MOCK = (Path(__file__).parent / "mock_wa.html").read_text(encoding="utf-8")
pytestmark = pytest.mark.skipif(not CHROME.is_file(), reason="local Chromium not available")


@pytest.fixture
def mock_wa(monkeypatch, tmp_path):
    delivered, launches = [], []
    orig = BrowserType.launch_persistent_context

    def handler(route):
        u = urllib.parse.urlparse(route.request.url)
        if u.path == "/__log":
            delivered.append(urllib.parse.parse_qs(u.query)["m"][0])
            return route.fulfill(status=204)
        return route.fulfill(status=200, content_type="text/html", body=MOCK)

    def patched(self, *a, **k):
        launches.append(list(k.get("args", [])))
        if launches_fail and any(x in k.get("args", []) for x in launches_fail):
            raise RuntimeError("GPU process isn't usable. Goodbye.")
        ctx = orig(self, *a, **k)
        ctx.route("https://web.whatsapp.com/**", handler)
        return ctx
    launches_fail = []
    monkeypatch.setattr(BrowserType, "launch_persistent_context", patched)
    monkeypatch.setattr(config, "bundled_chromium", lambda: CHROME)
    s = Settings(tmp_path / "s.json")
    yield s, delivered, launches, launches_fail


def connect(engine, timeout=40):
    engine.start()
    end = time.time() + timeout
    while engine.state not in (we.EngineState.CONNECTED, we.EngineState.ERROR) and time.time() < end:
        time.sleep(0.2)
    return engine.state


def test_pair_send_session_logout(mock_wa, tmp_path):
    s, delivered, launches, _ = mock_wa
    qrs, logs = [], []
    e = we.WhatsAppEngine(s, on_qr=lambda p: qrs.append(len(p)), on_log=logs.append)
    assert connect(e) == we.EngineState.CONNECTED
    assert e.me == "+919812345678" and PAIRED_FLAG.exists() and qrs and qrs[0] > 100
    assert e.browser_label == "bundled Chromium"
    pic = tmp_path / "ছবি & pic.png"
    from PIL import Image
    Image.new("RGB", (20, 20), "red").save(pic)
    doc = tmp_path / "doc file.pdf"
    doc.write_bytes(b"%PDF-1.4")
    assert e.send_message("919876543210", "Hello 👋\nline 2\n\nঅসম", None, 30).result(60) == "Sent"
    assert e.send_message("919876543211", "Caption {x}", str(pic), 30).result(60) == "Sent"
    assert e.send_message("919876543212", "Doc", str(doc), 30).result(60) == "Sent"
    with pytest.raises(we.RecipientError):
        e.send_message("919876500000", "x", None, 30).result(60)
    with pytest.raises(we.EngineError, match="Unsupported"):
        bad = tmp_path / "x.exe"
        bad.write_bytes(b"MZ")
        e.send_message("919876543213", "x", str(bad), 30).result(60)
    time.sleep(0.6)
    assert delivered[0] == "Hello 👋\nline 2\n\nঅসম"
    assert delivered[1].startswith("[mi:ছবি & pic.png] Caption")
    assert delivered[2].startswith("[di:doc file.pdf] Doc")
    e.shutdown()
    e2 = we.WhatsAppEngine(s)
    assert connect(e2) == we.EngineState.CONNECTED            # session kept, no QR
    e2.logout().result(40)
    assert e2.state == we.EngineState.DISCONNECTED and not PAIRED_FLAG.exists()
    assert not SESSION_DIR.exists()


def test_gpu_start_failure_falls_back_to_cpu(mock_wa):
    s, _, launches, launches_fail = mock_wa
    s.set("compute_device", "gpu")
    launches_fail.append("--enable-gpu-rasterization")       # GPU launch fails
    logs = []
    e = we.WhatsAppEngine(s, on_log=logs.append)
    assert connect(e) == we.EngineState.CONNECTED
    assert "--enable-gpu-rasterization" in launches[0] and "--disable-gpu" in launches[1]
    assert e.compute_label == "CPU only" and any("using CPU" in m for m in logs)
    e.shutdown()


def test_cpu_mode_flags(mock_wa):
    s, _, launches, _ = mock_wa
    s.set("compute_device", "cpu")
    e = we.WhatsAppEngine(s)
    assert connect(e) == we.EngineState.CONNECTED
    assert "--disable-gpu" in launches[0] and len(launches) == 1
    e.shutdown()


def test_renderer_crash_restarts_on_cpu(mock_wa):
    s, delivered, launches, _ = mock_wa
    s.set("compute_device", "auto")
    logs = []
    e = we.WhatsAppEngine(s, on_log=logs.append)
    assert connect(e) == we.EngineState.CONNECTED
    states = []
    e._on_state = lambda st, info: states.append(st)
    e._crashed = True                                         # what page.on("crash") sets
    end = time.time() + 40
    while not (we.EngineState.LOADING in states and e.state == we.EngineState.CONNECTED) \
            and time.time() < end:
        time.sleep(0.2)
    assert we.EngineState.LOADING in states                   # UI and queue see the restart
    assert any("restarting on CPU" in m for m in logs)
    assert "--disable-gpu" in launches[-1] and e.compute_label == "CPU only"
    assert e.send_message("919876543210", "after crash", None, 30).result(60) == "Sent"
    e.shutdown()


def test_real_renderer_crash_event_sets_flag(mock_wa):
    s, *_ = mock_wa
    e = we.WhatsAppEngine(s)
    assert connect(e) == we.EngineState.CONNECTED
    calls = []

    def crash():
        try:
            e.page.goto("chrome://crash", timeout=5000)
        except Exception as exc:  # noqa: BLE001 - navigation fails because the page died
            calls.append(type(exc).__name__)
    # run on the engine thread through the command queue
    from concurrent.futures import Future
    fut = Future()
    e._cmds.put(("send", ("0", "", None, 5), fut))            # harmless queue tick
    fut.exception(30)
    e._do_send = lambda *a: crash() or "x"
    f2 = e.send_message("1", "", None, 5)
    f2.exception(30)
    end = time.time() + 30
    while not e._force_cpu and time.time() < end:
        time.sleep(0.2)
    assert e._force_cpu, "renderer crash did not trigger CPU restart"
    e.shutdown()


def test_whatsapp_dispatch_through_queue(mock_wa):
    from channels import WhatsAppChannel
    from contacts import make_recipient
    from queue_manager import Callbacks, QueueManager, RunState
    s, delivered, _, _ = mock_wa
    for k, v in (("delay_min", 3), ("delay_max", 3), ("batch_size", 0)):
        s.set(k, v)
    e = we.WhatsAppEngine(s)
    assert connect(e) == we.EngineState.CONNECTED
    recs = [make_recipient("+919876543210", "Asha", "R1"),
            make_recipient("+919876500000", "Not on WA"),
            make_recipient("+919876543210", "Dupe"),
            make_recipient("", "Email only", email="x@y.org"),
            make_recipient("+919876543211", "Rahul", "R2")]
    q = QueueManager(s, Callbacks())
    q.start(WhatsAppChannel(e, "Hi {Name}, room {Var1|?}", None), recs)
    q.join(120)
    assert q.state == RunState.FINISHED
    assert [j.status.value for j in q.jobs] == ["Sent", "Failed", "Skipped", "Skipped", "Sent"]
    time.sleep(0.5)
    assert delivered == ["Hi Asha, room R1", "Hi Rahul, room R2"]
    e.shutdown()
