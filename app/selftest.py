"""
selftest.py - Built-in check of an installed/built CommMate.

    VU3INI-CommMate.exe --self-test result.json          (Windows)
    "VU3INI CommMate.app/Contents/MacOS/VU3INI CommMate" --self-test result.json

Runs without showing any window: imports every module, checks the bundled
assets, draws the splash screens off-screen, starts the bundled browser
headless, and stores/reads/deletes a test secret in the system's protected
storage. Writes a JSON report and exits 0 when everything passed.
"""
from __future__ import annotations

import json
import os
import platform
import sys
import tempfile
import time
import traceback
from pathlib import Path


def run(out_path: str) -> int:
    results: list[dict] = []

    def check(name, fn):
        t0 = time.perf_counter()
        try:
            detail = fn() or "ok"
            results.append({"check": name, "ok": True, "detail": str(detail)[:300],
                            "seconds": round(time.perf_counter() - t0, 2)})
        except Exception as exc:  # noqa: BLE001 - every failure is reported, none hidden
            results.append({"check": name, "ok": False,
                            "detail": f"{exc.__class__.__name__}: {exc}"[:500],
                            "trace": traceback.format_exc()[-1500:],
                            "seconds": round(time.perf_counter() - t0, 2)})

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    def imports():
        import importlib
        for mod in ("channels", "contacts", "email_engine", "email_ui", "help_viewer", "main",
                    "prefs_dialog", "queue_manager", "splash", "updater", "whatsapp_engine"):
            importlib.import_module(mod)
        from config import APP_VERSION
        return f"version {APP_VERSION}"

    def assets():
        from config import resource_path
        need = ["assets/terms.txt", "assets/help/help.html", "assets/logo.png",
                "assets/help/img/email.png"]
        missing = [n for n in need if not resource_path(n).is_file()]
        if missing:
            raise FileNotFoundError(", ".join(missing))
        return "all present"

    def qt_screens():
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication(sys.argv[:1])
        import main
        import splash
        logo = main.load_logo()
        if logo.isNull():
            raise RuntimeError("logo did not load")
        t = splash.TermsSplash(logo)
        c = splash.CreditsSplash(logo)
        t.show()
        c.show()
        app.processEvents()
        sizes = (t.card.width(), t.card.height())
        if t.grab().isNull() or c.grab().isNull():
            raise RuntimeError("splash screens could not be drawn")
        t.done(0)
        c.accept()
        return f"Qt {__import__('PySide6').__version__}, terms card {sizes[0]}x{sizes[1]} px"

    def browser():
        import config
        from playwright.sync_api import sync_playwright
        attempts = []
        bundled = config.bundled_chromium()
        if bundled:
            attempts.append(("bundled Chromium", {"executable_path": str(bundled)}))
        attempts.append(("Playwright Chromium", {"channel": "chromium"}))
        errors = []
        with sync_playwright() as pw:
            for label, extra in attempts:
                try:
                    b = pw.chromium.launch(headless=True, **extra)
                except Exception as exc:  # noqa: BLE001 - try the next one
                    errors.append(f"{label}: {str(exc).splitlines()[0][:150]}")
                    continue
                page = b.new_page()
                page.set_content("<h1 id='x'>CommMate self-test</h1>")
                txt = page.inner_text("#x")
                version = b.version
                b.close()
                if txt != "CommMate self-test":
                    raise RuntimeError("page content mismatch")
                return f"{label} {version}"
        raise RuntimeError("; ".join(errors))

    def secrets():
        import secrets_store as ss
        if not ss.available():
            return f"skipped: {ss.backend_name()}"
        name = f"selftest-{os.getpid()}"
        tok = ss.store(name, "CommMate-selftest-ünïcode")
        try:
            if ss.load(tok) != "CommMate-selftest-ünïcode":
                raise RuntimeError("secret round-trip mismatch")
        finally:
            ss.delete(tok)
        return ss.backend_name()

    def settings_roundtrip():
        from config import Settings
        with tempfile.TemporaryDirectory() as d:
            s = Settings(Path(d) / "s.json")
            s.set("theme", "dark")
            if Settings(Path(d) / "s.json").get("theme") != "dark":
                raise RuntimeError("settings not saved")
        return "ok"

    for name, fn in (("imports", imports), ("assets", assets), ("qt_screens", qt_screens),
                     ("browser", browser), ("secret_storage", secrets),
                     ("settings", settings_roundtrip)):
        check(name, fn)

    report = {"app": "VU3INI CommMate", "platform": platform.platform(),
              "machine": platform.machine(), "python": sys.version.split()[0],
              "frozen": bool(getattr(sys, "frozen", False)),
              "passed": all(r["ok"] for r in results), "checks": results}
    Path(out_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report["passed"] else 1
