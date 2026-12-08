"""workers.py - Run slow work (network tests, sign-in, look-ups) off the UI thread."""
from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)


class _Relay(QObject):
    done = Signal(object, object)          # result, exception


class BackgroundTask:
    """BackgroundTask(fn, on_done).start(); on_done(result, error) runs on the UI thread."""

    _alive: set = set()                    # keep Python objects alive until finished

    def __init__(self, fn, on_done, *args):
        self.fn, self.args = fn, args
        self.relay = _Relay()
        self.relay.done.connect(on_done)
        self.relay.done.connect(lambda *_: BackgroundTask._alive.discard(self))

    def start(self) -> "BackgroundTask":
        BackgroundTask._alive.add(self)
        threading.Thread(target=self._run, daemon=True, name="bg-task").start()
        return self

    def _run(self) -> None:
        try:
            result = self.fn(*self.args)
        except Exception as exc:  # noqa: BLE001 - handed to the UI callback
            log.info("background task failed: %s", exc)
            self.relay.done.emit(None, exc)
            return
        self.relay.done.emit(result, None)
