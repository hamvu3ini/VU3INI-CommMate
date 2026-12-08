"""
whatsapp_engine.py - Drives WhatsApp Web (Multi-Device) through Playwright.

Design
------
* Playwright's sync API is not thread-safe, so ONE dedicated engine thread owns
  the browser. Everything else talks to it through a command queue and gets
  results back as ``concurrent.futures.Future`` objects.
* The browser uses a *persistent profile* (``SESSION_DIR``), so after the first
  QR scan the link survives restarts until the user logs out (here or from the
  phone's "Linked devices" screen).
* The QR code is streamed to the UI as PNG bytes via the ``on_qr`` callback.
"""
from __future__ import annotations

import hashlib
import io
import logging
import queue
import random
import shutil
import threading
import time
from concurrent.futures import Future
from enum import Enum
from pathlib import Path
from urllib.parse import quote

import config  # sets PLAYWRIGHT_BROWSERS_PATH before playwright is imported
from config import PAIRED_FLAG, SESSION_DIR
from wa_selectors import INVALID_NUMBER_TEXTS, LOCALSTORAGE_ME_KEYS, load_selectors

log = logging.getLogger(__name__)

WA_URL = "https://web.whatsapp.com/"
MEDIA_EXT = {".jpg", ".jpeg", ".png", ".mp4"}
DOC_EXT = {".pdf", ".docx", ".xlsx", ".zip"}
SUPPORTED_EXT = MEDIA_EXT | DOC_EXT


class EngineState(str, Enum):
    DISCONNECTED = "Disconnected"
    STARTING = "Starting"
    LOADING = "Loading"
    AWAITING_SCAN = "Awaiting Scan"
    CONNECTED = "Connected"
    ERROR = "Error"


class EngineError(Exception):
    """Technical problem (browser, network, WhatsApp UI changed...)."""


class RecipientError(Exception):
    """Problem specific to one recipient (e.g. number not on WhatsApp)."""


class _GpuCrash(Exception):
    """Internal: the page crashed while GPU rendering was in use."""


class _Closed(Exception):
    """Internal: browser window/context was closed."""


def _is_closed_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(s in msg for s in ("target page, context or browser has been closed",
                                  "browser has been closed", "target closed",
                                  "context closed", "connection closed"))


class WhatsAppEngine:
    def __init__(self, settings, on_state=None, on_qr=None, on_log=None):
        self.settings = settings
        self._on_state = on_state or (lambda state, info: None)
        self._on_qr = on_qr or (lambda png: None)
        self._on_log = on_log or (lambda msg: None)
        self._cmds: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.state = EngineState.DISCONNECTED
        self.me = ""            # "+919876543210" once connected
        self.browser_label = ""
        self.compute_label = ""
        self._force_cpu = False
        self._crashed = False
        self.ctx = None
        self.page = None
        self._last_qr_hash = ""
        self.sel = load_selectors()

    # ================================================================ public API
    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @property
    def connected(self) -> bool:
        return self.state == EngineState.CONNECTED

    def start(self) -> None:
        """Launch the browser and begin pairing / restoring the session."""
        with self._lock:
            if self.is_running():
                return
            self.sel = load_selectors()
            self._cmds = queue.Queue()
            self._thread = threading.Thread(target=self._run, name="wa-engine", daemon=True)
            self._thread.start()

    def logout(self) -> Future:
        """Log out on WhatsApp (best effort) and wipe the local session."""
        fut: Future = Future()
        if self.is_running():
            self._cmds.put(("logout", (), fut))
        else:
            self._wipe_session()
            self._set_state(EngineState.DISCONNECTED, "Logged out")
            fut.set_result(True)
        return fut

    def shutdown(self, wait: float = 10.0) -> None:
        if self.is_running():
            fut: Future = Future()
            self._cmds.put(("quit", (), fut))
            self._thread.join(wait)

    def send_message(self, digits: str, text: str, attachment: str | None = None,
                     timeout: float | None = None) -> Future:
        """Queue one message. The Future resolves to a detail string or raises
        RecipientError / EngineError."""
        fut: Future = Future()
        if not self.is_running():
            fut.set_exception(EngineError("WhatsApp engine is not running."))
            return fut
        timeout = float(timeout or self.settings.get("send_timeout") or 90)
        self._cmds.put(("send", (digits, text, attachment, timeout), fut))
        return fut

    # ================================================================ thread
    def _set_state(self, state: EngineState, info: str = "") -> None:
        changed = state != self.state
        self.state = state
        if changed or info:
            log.info("Engine state: %s %s", state.value, info)
            self._on_state(state, info)

    def _emit_log(self, msg: str) -> None:
        log.info(msg)
        self._on_log(msg)

    def _run(self) -> None:
        self._set_state(EngineState.STARTING, "Launching browser…")
        self._last_qr_hash = ""
        error = None
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                for _attempt in range(2):
                    self._crashed = False
                    self._launch(pw)
                    try:
                        self._loop()
                        break
                    except _GpuCrash:
                        # Renderer/GPU process died (often out of GPU memory):
                        # restart once with CPU rendering. The session is kept.
                        self._emit_log("Browser rendering crashed; restarting on CPU.")
                        self._set_state(EngineState.LOADING, "Restarting the browser on CPU")
                        self._close_browser()
                        self._force_cpu = True
        except _Closed:
            self._emit_log("Browser window was closed.")
        except Exception as exc:  # noqa: BLE001
            if _is_closed_error(exc):
                self._emit_log("Browser was closed.")
            else:
                log.exception("Engine crashed")
                error = str(exc).splitlines()[0][:300] if str(exc) else exc.__class__.__name__
                if "net::ERR_" in error:
                    code = error[error.index("net::ERR_") + 5:].split()[0]
                    error = ("Cannot reach web.whatsapp.com - check the internet connection, "
                             f"proxy or firewall ({code}).")
        finally:
            self._close_browser()
            # Fail anything still waiting in the queue.
            while True:
                try:
                    _, _, fut = self._cmds.get_nowait()
                except queue.Empty:
                    break
                if not fut.done():
                    fut.set_exception(EngineError("Engine stopped."))
            if error:
                self._set_state(EngineState.ERROR, error)
            elif self.state != EngineState.DISCONNECTED:
                self._set_state(EngineState.DISCONNECTED, "")

    GPU_ARGS = {
        "auto": [],                                        # Chromium decides; CPU fallback below
        "gpu": ["--ignore-gpu-blocklist", "--enable-gpu-rasterization", "--enable-zero-copy"],
        "cpu": ["--disable-gpu", "--disable-gpu-compositing", "--disable-software-rasterizer"],
    }

    def _compute_mode(self) -> str:
        if self._force_cpu:
            return "cpu"
        mode = self.settings.get("compute_device")
        return mode if mode in self.GPU_ARGS else "auto"

    def _launch(self, pw) -> None:
        SESSION_DIR.mkdir(parents=True, exist_ok=True)
        headless = not bool(self.settings.get("show_browser"))
        base_args = ["--lang=en-US", "--disable-blink-features=AutomationControlled",
                     "--no-default-browser-check", "--no-first-run"]
        base = dict(user_data_dir=str(SESSION_DIR), headless=headless,
                    viewport={"width": 1280, "height": 900}, locale="en-US",
                    ignore_default_args=["--enable-automation"])
        bundled = config.bundled_chromium()
        browsers = []
        if self.settings.get("browser") == "msedge":
            browsers.append(("Microsoft Edge", {"channel": "msedge"}))
        if bundled:
            browsers.append(("bundled Chromium", {"executable_path": str(bundled)}))
        browsers.append(("Playwright Chromium", {"channel": "chromium"}))
        if self.settings.get("browser") != "msedge":
            browsers.append(("Microsoft Edge", {"channel": "msedge"}))
        browsers.append(("Google Chrome", {"channel": "chrome"}))

        mode = self._compute_mode()
        modes = [mode] if mode == "cpu" else [mode, "cpu"]     # GPU failure -> CPU
        errors = []
        for label, extra in browsers:
            for m in modes:
                try:
                    self.ctx = pw.chromium.launch_persistent_context(
                        **base, **extra, args=base_args + self.GPU_ARGS[m])
                    self.browser_label = label
                    self.compute_label = {"auto": "GPU when available (auto)",
                                          "gpu": "GPU", "cpu": "CPU only"}[m]
                    if m == "cpu" and mode != "cpu":
                        self._force_cpu = True
                        self._emit_log("GPU start failed; using CPU rendering instead.")
                    self._emit_log(f"Browser: {label}, rendering: {self.compute_label}")
                    break
                except Exception as exc:  # noqa: BLE001 - try the next option
                    msg = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
                    if "ProcessSingleton" in msg or ("profile" in msg.lower() and "in use" in msg.lower()):
                        raise EngineError("The WhatsApp session folder is in use by another "
                                          "copy of this app.") from exc
                    log.warning("Could not start %s (%s): %s", label, m, msg)
                    errors.append(f"{label}/{m}: {msg[:140]}")
                    if "Executable doesn't exist" in msg or "is not found" in msg:
                        break                            # no point retrying in CPU mode
            if self.ctx is not None:
                break
        if self.ctx is None:
            raise EngineError("No usable browser could be started.\n" + "\n".join(errors[:6]))

        self.ctx.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.page.set_default_timeout(15000)
        self.page.on("crash", lambda *_: setattr(self, "_crashed", True))

        # Headless Chromium advertises "HeadlessChrome"; WhatsApp Web refuses
        # such browsers. Present a normal Chrome user agent instead.
        try:
            ua = self.page.evaluate("navigator.userAgent")
            if "Headless" in ua:
                self._cdp = self.ctx.new_cdp_session(self.page)
                self._cdp.send("Emulation.setUserAgentOverride", {
                    "userAgent": ua.replace("HeadlessChrome", "Chrome"),
                    "acceptLanguage": "en-US,en", "platform": "Win32"})
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not override user agent: %s", exc)

        self._set_state(EngineState.LOADING, "Opening WhatsApp Web…")
        self.page.goto(WA_URL, wait_until="domcontentloaded", timeout=90000)

    def _loop(self) -> None:
        last_poll = 0.0
        while True:
            if self._crashed and not self._force_cpu:
                raise _GpuCrash()
            try:
                name, args, fut = self._cmds.get(timeout=0.4)
            except queue.Empty:
                name = None
            if name == "quit":
                fut.set_result(True)
                return
            if name == "logout":
                try:
                    self._do_logout()
                finally:
                    fut.set_result(True)
                return
            if name == "send":
                if fut.set_running_or_notify_cancel():
                    try:
                        fut.set_result(self._do_send(*args))
                    except BaseException as exc:  # noqa: BLE001
                        if _is_closed_error(exc):
                            fut.set_exception(EngineError("Browser was closed."))
                            raise _Closed() from exc
                        fut.set_exception(exc)
                last_poll = time.monotonic()
                continue

            interval = 6.0 if self.state == EngineState.CONNECTED else 1.5
            if time.monotonic() - last_poll >= interval:
                last_poll = time.monotonic()
                try:
                    self._poll()
                except Exception as exc:  # noqa: BLE001
                    if _is_closed_error(exc):
                        raise _Closed() from exc
                    log.debug("poll error: %s", exc)

    # ================================================================ helpers
    def _find(self, role: str, visible: bool = True, root=None):
        root = root or self.page
        for sel in self.sel.get(role, []):
            try:
                loc = root.locator(sel).first
                if loc.count() and (not visible or loc.is_visible()):
                    return loc
            except Exception as exc:  # noqa: BLE001
                if _is_closed_error(exc):
                    raise
        return None

    def _wait_for(self, role: str, timeout: float, visible: bool = True):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            loc = self._find(role, visible)
            if loc is not None:
                return loc
            time.sleep(0.25)
        return None

    def _css(self, role: str) -> str:
        return ", ".join(self.sel.get(role, []))

    def _type_multiline(self, text: str) -> None:
        kb = self.page.keyboard
        for i, line in enumerate(text.split("\n")):
            if i:
                kb.press("Shift+Enter")
            if line:
                kb.insert_text(line)   # handles emoji and any Unicode script
            time.sleep(random.uniform(0.02, 0.08))

    def _popup_text(self) -> str:
        pop = self._find("popup")
        if pop is None:
            return ""
        try:
            return pop.inner_text(timeout=2000).strip().lower()
        except Exception:  # noqa: BLE001
            return ""

    def _close_popup(self) -> None:
        btn = self._find("popup_ok")
        if btn is not None:
            try:
                btn.click(timeout=3000)
            except Exception:  # noqa: BLE001
                log.debug("ignored UI error", exc_info=True)

    # ================================================================ pairing
    def _poll(self) -> None:
        if self._find("logged_in") is not None:
            if self.state != EngineState.CONNECTED:
                self.me = self._read_me()
                try:
                    PAIRED_FLAG.touch()
                except OSError as exc:
                    log.warning("Could not save the paired flag: %s", exc)
                self._on_qr(b"")  # clear QR in UI
                self._set_state(EngineState.CONNECTED, self.me)
            return

        png = self._grab_qr()
        if png:
            if self.state == EngineState.CONNECTED:
                self._emit_log("Session was logged out from the phone. Scan the QR again.")
                PAIRED_FLAG.unlink(missing_ok=True)
                self.me = ""
            h = hashlib.sha256(png).hexdigest()
            if h != self._last_qr_hash:
                self._last_qr_hash = h
                self._on_qr(png)
            if self.state != EngineState.AWAITING_SCAN:
                self._set_state(EngineState.AWAITING_SCAN, "Scan the QR code with your phone")
            return

        # Expired QR shows a "click to reload" button.
        btn = self._find("qr_reload")
        if btn is not None:
            try:
                btn.click(timeout=3000)
                self._emit_log("QR code expired - requested a new one.")
            except Exception:  # noqa: BLE001
                log.debug("ignored UI error", exc_info=True)
            return

        # Transient loading screens never downgrade an established connection.
        if self.state not in (EngineState.CONNECTED, EngineState.LOADING):
            self._set_state(EngineState.LOADING, "Loading WhatsApp Web…")

    def _grab_qr(self) -> bytes:
        canvas = self._find("qr_canvas")
        if canvas is not None:
            try:
                return canvas.screenshot(type="png", timeout=5000)
            except Exception:  # noqa: BLE001
                log.debug("ignored UI error", exc_info=True)
        ref_el = self._find("qr_ref", visible=False)
        if ref_el is not None:
            ref = ref_el.get_attribute("data-ref") or ""
            if len(ref) > 20:
                import qrcode
                img = qrcode.make(ref, border=2, box_size=8)
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                return buf.getvalue()
        return b""

    def _read_me(self) -> str:
        try:
            raw = self.page.evaluate(
                "(keys) => { for (const k of keys) { const v = localStorage.getItem(k);"
                " if (v) return v; } return ''; }", LOCALSTORAGE_ME_KEYS)
        except Exception:  # noqa: BLE001
            raw = ""
        raw = (raw or "").strip().strip('"')
        digits = "".join(ch for ch in raw.split("@")[0].split(":")[0] if ch.isdigit())
        return f"+{digits}" if digits else ""

    # ================================================================ sending
    def _wait_for_chat(self, timeout: float):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            txt = self._popup_text()
            if txt and "starting chat" not in txt and any(t in txt for t in INVALID_NUMBER_TEXTS):
                self._close_popup()
                raise RecipientError("Number is not registered on WhatsApp")
            box = self._find("compose_box")
            if box is not None:
                return box
            if self._find("qr_canvas") is not None:
                self._set_state(EngineState.AWAITING_SCAN, "Session logged out")
                raise EngineError("WhatsApp session was logged out.")
            time.sleep(0.3)
        raise EngineError("Chat did not open in time (slow network or WhatsApp UI changed).")

    def _count_out(self) -> int:
        try:
            return self.page.locator(self._css("message_out")).count()
        except Exception:  # noqa: BLE001
            return 0

    def _confirm_sent(self, before: int, timeout: float) -> str:
        deadline = time.monotonic() + timeout
        appeared = False
        while time.monotonic() < deadline:
            if self._count_out() > before:
                appeared = True
                break
            txt = self._popup_text()
            if txt and any(k in txt for k in ("too large", "exceed", "couldn't", "can't be sent")):
                self._close_popup()
                raise EngineError("WhatsApp rejected the message: " + txt[:120])
            time.sleep(0.3)
        if not appeared:
            return "Sent (delivery tick not observed)"
        last = self.page.locator(self._css("message_out")).last
        while time.monotonic() < deadline:
            try:
                if last.locator(self._css("msg_error")).count():
                    raise EngineError("WhatsApp showed a send error for this message.")
                if not last.locator(self._css("msg_pending")).count():
                    return "Sent"
            except EngineError:
                raise
            except Exception:  # noqa: BLE001
                log.debug("ignored UI error", exc_info=True)
            time.sleep(0.5)
        raise EngineError("Timed out while the message was still uploading.")

    def _do_send(self, digits: str, text: str, attachment: str | None, timeout: float) -> str:
        if self.state != EngineState.CONNECTED:
            raise EngineError("WhatsApp is not connected.")
        text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
        if attachment:
            path = Path(attachment)
            if not path.is_file():
                raise EngineError(f"Attachment not found: {path}")
            if path.suffix.lower() not in SUPPORTED_EXT:
                raise EngineError(f"Unsupported attachment type: {path.suffix}")

        use_prefill = bool(text) and not attachment and len(quote(text, safe="")) < 6000
        url = f"{WA_URL}send?phone={digits}"
        if use_prefill:
            url += "&text=" + quote(text, safe="")
        self.page.goto(url, wait_until="domcontentloaded", timeout=60000)
        box = self._wait_for_chat(timeout=min(60.0, timeout))
        time.sleep(random.uniform(0.6, 1.4))
        before = self._count_out()

        if attachment:
            caption_done = self._send_attachment(Path(attachment), text)
            result = self._confirm_sent(before, timeout)
            if text and not caption_done:
                # No caption field (rare): send the text as a follow-up message.
                box = self._wait_for("compose_box", 15)
                if box is None:
                    raise EngineError("Attachment sent but the text could not be typed.")
                before = self._count_out()
                box.click()
                self._type_multiline(text)
                self.page.keyboard.press("Enter")
                result = self._confirm_sent(before, 45)
            return result

        # ---- text only
        if use_prefill:
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline and not box.inner_text().strip():
                time.sleep(0.25)
        if not box.inner_text().strip():
            box.click()
            self._type_multiline(text)
        time.sleep(random.uniform(0.3, 0.9))
        btn = self._find("send_button")
        if btn is not None:
            btn.click()
        else:
            box.press("Enter")
        return self._confirm_sent(before, timeout)

    def _send_attachment(self, path: Path, caption: str) -> bool:
        """Attach a file, add the caption, press send. Returns True if the
        caption was typed into the preview."""
        is_media = path.suffix.lower() in MEDIA_EXT
        btn = self._wait_for("attach_button", 15)
        if btn is None:
            raise EngineError("Attach button not found (WhatsApp UI changed?).")
        btn.click()
        time.sleep(0.7)

        inp = self._find("media_input" if is_media else "document_input", visible=False)
        if inp is not None:
            inp.set_input_files(str(path))
        else:
            item = self._wait_for("attach_menu_media" if is_media else "attach_menu_document", 6)
            if item is None:
                raise EngineError("Attachment menu not found (WhatsApp UI changed?).")
            with self.page.expect_file_chooser(timeout=10000) as fc:
                item.click()
            fc.value.set_files(str(path))

        deadline = time.monotonic() + 90
        send = None
        while time.monotonic() < deadline:
            send = self._find("media_send")
            if send is not None:
                break
            txt = self._popup_text()
            if txt and any(k in txt for k in ("too large", "exceed", "not supported", "couldn't")):
                self._close_popup()
                raise EngineError("WhatsApp rejected the file: " + txt[:120])
            time.sleep(0.3)
        if send is None:
            raise EngineError("File preview did not open in time.")

        caption_done = False
        if caption:
            cap = self._find("caption_box")
            if cap is not None:
                cap.click()
                self._type_multiline(caption)
                caption_done = True
        time.sleep(random.uniform(0.5, 1.0))
        send = self._find("media_send") or send
        send.click()
        return caption_done

    # ================================================================ logout
    def _do_logout(self) -> None:
        self._emit_log("Logging out…")
        try:
            if self.state == EngineState.CONNECTED:
                menu = self._wait_for("menu_button", 8)
                if menu is not None:
                    menu.click()
                    item = self._wait_for("menu_logout", 5)
                    if item is not None:
                        item.click()
                        ok = self._wait_for("confirm_logout", 5)
                        if ok is not None:
                            ok.click()
                            self._wait_for("qr_canvas", 15)
        except Exception as exc:  # noqa: BLE001
            log.warning("In-app logout failed (session will still be wiped): %s", exc)
        finally:
            self._close_browser()
            self._wipe_session()
            self._set_state(EngineState.DISCONNECTED, "Logged out")
            self._on_qr(b"")

    def _close_browser(self) -> None:
        try:
            if self.ctx is not None:
                self.ctx.close()
        except Exception:  # noqa: BLE001
            log.debug("ignored UI error", exc_info=True)
        self.ctx = None
        self.page = None

    def _wipe_session(self) -> None:
        self.me = ""
        PAIRED_FLAG.unlink(missing_ok=True)
        for _ in range(5):          # Chromium may hold file locks briefly on Windows
            shutil.rmtree(SESSION_DIR, ignore_errors=True)
            if not SESSION_DIR.exists():
                break
            time.sleep(0.5)
