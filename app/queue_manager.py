"""
queue_manager.py - One thread-safe dispatch worker for every channel
(WhatsApp and Email).

* Recipients are processed one at a time, never in parallel.
* Random delay between messages, a longer break after every N sends and an
  optional per-hour cap (email providers enforce one).
* Pause / Resume / Stop take effect immediately, even during a delay.
* Auto-pause when the channel is not ready or after N technical failures.
* CSV delivery report with spreadsheet-formula protection.
"""
from __future__ import annotations

import csv
import logging
import random
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

from contacts import Recipient, csv_safe

log = logging.getLogger(__name__)


class RecipientFailure(Exception):
    """This recipient failed; carry on with the next one."""


class JobStatus(str, Enum):
    PENDING = "Pending"
    SENDING = "Sending"
    SENT = "Sent"
    FAILED = "Failed"
    SKIPPED = "Skipped"


class RunState(str, Enum):
    IDLE = "Idle"
    RUNNING = "Running"
    PAUSED = "Paused"
    STOPPING = "Stopping"
    FINISHED = "Finished"


class Channel:
    """Interface a channel implements. See WhatsAppChannel / EmailChannel."""
    name = "Channel"
    settings_prefix = ""            # "" -> delay_min ... ; "email_" -> email_delay_min ...
    per_hour_key = ""

    def ready(self) -> bool: ...
    def not_ready_reason(self) -> str: return "Not connected"
    def key(self, rec: Recipient) -> str: ...
    def check(self, rec: Recipient) -> str: ...          # "" or reason to skip
    def summary(self, rec: Recipient) -> str: ...        # text stored in the report
    def address(self, rec: Recipient) -> str: ...
    def attachment_label(self) -> str: return ""
    def begin(self) -> None: pass
    def send(self, rec: Recipient, timeout: float) -> str: ...
    def end(self) -> None: pass


@dataclass
class Job:
    index: int
    recipient: Recipient
    summary: str
    status: JobStatus = JobStatus.PENDING
    detail: str = ""
    timestamp: str = ""
    attempts: int = 0


@dataclass
class Counts:
    total: int = 0
    sent: int = 0
    failed: int = 0
    skipped: int = 0

    @property
    def done(self) -> int:
        return self.sent + self.failed + self.skipped

    @property
    def pending(self) -> int:
        return self.total - self.done


def _noop(*_a, **_k):
    pass


@dataclass
class Callbacks:
    on_job: callable = _noop        # (Job)
    on_progress: callable = _noop   # (Counts)
    on_state: callable = _noop      # (RunState, str)
    on_log: callable = _noop        # (str)
    on_wait: callable = _noop       # (seconds_remaining: int, reason: str)


class QueueManager:
    MAX_JOBS = 100_000

    def __init__(self, settings, callbacks: Callbacks | None = None, clock=time.monotonic,
                 sleeper=time.sleep):
        self.settings = settings
        self.cb = callbacks or Callbacks()
        self.channel: Channel | None = None
        self.jobs: list[Job] = []
        self.counts = Counts()
        self.state = RunState.IDLE
        self._lock = threading.RLock()
        self._run_evt = threading.Event()
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._clock = clock
        self._sleep_fn = sleeper
        self._sent_times: deque = deque()
        self.started_at: datetime | None = None
        self.finished_at: datetime | None = None

    # ------------------------------------------------------------- helpers
    def _s(self, key: str):
        return self.settings.get(self.channel.settings_prefix + key)

    def _now(self) -> str:
        fmt_time = getattr(self.settings, "fmt_time", None)
        return fmt_time(datetime.now()) if fmt_time else datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # ------------------------------------------------------------- control
    @property
    def busy(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, channel: Channel, recipients: list[Recipient]) -> None:
        if self.busy:
            raise RuntimeError("A dispatch is already running.")
        if len(recipients) > self.MAX_JOBS:
            raise ValueError(f"At most {self.MAX_JOBS} recipients per run.")
        self.channel = channel
        seen: set[str] = set()
        skip_dupes = bool(self.settings.get("skip_duplicates"))
        jobs = []
        for i, rec in enumerate(recipients, 1):
            reason = channel.check(rec)
            job = Job(i, rec, "" if reason else channel.summary(rec))
            key = channel.key(rec)
            if reason:
                job.status, job.detail = JobStatus.SKIPPED, reason
            elif skip_dupes and key in seen:
                job.status, job.detail = JobStatus.SKIPPED, "Duplicate recipient"
            if job.status == JobStatus.SKIPPED:
                job.timestamp = self._now()
            if key:
                seen.add(key)
            jobs.append(job)
        with self._lock:
            self.jobs = jobs
            self.counts = Counts(total=len(jobs),
                                 skipped=sum(j.status == JobStatus.SKIPPED for j in jobs))
        self._stop_evt.clear()
        self._run_evt.set()
        self._sent_times.clear()
        self.started_at, self.finished_at = datetime.now(), None
        self._thread = threading.Thread(target=self._worker, name="dispatch", daemon=True)
        self._set_state(RunState.RUNNING, channel.name)
        for j in jobs:
            self.cb.on_job(j)
        self.cb.on_progress(self.counts)
        self._thread.start()

    def pause(self, reason: str = "Paused by user") -> None:
        if self.busy and self.state == RunState.RUNNING:
            self._run_evt.clear()
            self._set_state(RunState.PAUSED, reason)
            self.cb.on_log(f"Paused: {reason}")

    def resume(self) -> None:
        if self.busy and self.state == RunState.PAUSED:
            self._run_evt.set()
            self._set_state(RunState.RUNNING, "")
            self.cb.on_log("Resumed")

    def stop(self) -> None:
        if self.busy:
            self._stop_evt.set()
            self._run_evt.set()
            self._set_state(RunState.STOPPING, "Finishing the current message")
            self.cb.on_log("Stop requested")

    def join(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    # ------------------------------------------------------------- worker
    def _set_state(self, state: RunState, info: str) -> None:
        self.state = state
        self.cb.on_state(state, info)

    def _wait_running(self) -> bool:
        while not self._run_evt.wait(0.25):
            if self._stop_evt.is_set():
                return False
        return not self._stop_evt.is_set()

    def _sleep(self, seconds: float, reason: str) -> bool:
        end = self._clock() + seconds
        last_shown = None
        while True:
            if self._stop_evt.is_set():
                self.cb.on_wait(0, "")
                return False
            if not self._run_evt.is_set():
                remaining = end - self._clock()
                if not self._wait_running():
                    self.cb.on_wait(0, "")
                    return False
                end = self._clock() + remaining
            remaining = end - self._clock()
            if remaining <= 0:
                self.cb.on_wait(0, "")
                return True
            sec = int(remaining + 0.999)
            if sec != last_shown:
                last_shown = sec
                self.cb.on_wait(sec, reason)
            self._sleep_fn(min(0.2, remaining))

    def _hour_cap_wait(self) -> float:
        cap = int(self.settings.get(self.channel.per_hour_key) or 0) if self.channel.per_hour_key else 0
        if cap <= 0:
            return 0.0
        now = self._clock()
        while self._sent_times and now - self._sent_times[0] >= 3600:
            self._sent_times.popleft()
        if len(self._sent_times) < cap:
            return 0.0
        return 3600 - (now - self._sent_times[0]) + 1

    def _finish_job(self, job: Job, status: JobStatus, detail: str) -> None:
        with self._lock:
            job.status, job.detail, job.timestamp = status, detail, self._now()
            if status == JobStatus.SENT:
                self.counts.sent += 1
            elif status == JobStatus.FAILED:
                self.counts.failed += 1
            elif status == JobStatus.SKIPPED:
                self.counts.skipped += 1
        self.cb.on_job(job)
        self.cb.on_progress(self.counts)

    def _worker(self) -> None:
        ch = self.channel
        tech_failures = 0
        sent_since_break = 0
        first = True
        try:
            try:
                ch.begin()
            except Exception as exc:  # noqa: BLE001 - shown to the user, run pauses
                self.cb.on_log(f"{ch.name}: {exc}")
                self.pause(str(exc)[:200])
            for job in self.jobs:
                if job.status != JobStatus.PENDING:
                    continue
                if not self._wait_running():
                    break
                if not first:
                    dmin = float(self._s("delay_min"))
                    dmax = max(dmin, float(self._s("delay_max")))
                    batch = int(self._s("batch_size") or 0)
                    if batch and sent_since_break >= batch:
                        bmin = float(self._s("batch_break_min"))
                        bmax = max(bmin, float(self._s("batch_break_max")))
                        pause_for = random.uniform(bmin, bmax)
                        self.cb.on_log(f"Batch break of {int(pause_for)} s after {batch} messages")
                        sent_since_break = 0
                        if not self._sleep(pause_for, "Batch break"):
                            break
                    elif not self._sleep(random.uniform(dmin, dmax), "Next message in"):
                        break
                first = False

                cap_wait = self._hour_cap_wait()
                if cap_wait > 0:
                    self.cb.on_log(f"Hourly limit reached; waiting {int(cap_wait // 60)} min")
                    if not self._sleep(cap_wait, "Hourly limit, resuming in"):
                        break

                while not ch.ready():
                    if self.state == RunState.RUNNING:
                        self.pause(f"{ch.not_ready_reason()} - fix it, then press Resume")
                    if not self._wait_running():
                        break
                    if not ch.ready():
                        self._sleep_fn(0.5)
                if self._stop_evt.is_set():
                    break

                with self._lock:
                    job.status, job.attempts = JobStatus.SENDING, job.attempts + 1
                self.cb.on_job(job)
                target = ch.address(job.recipient)
                timeout = float(self._s("timeout") if ch.settings_prefix else
                                self.settings.get("send_timeout") or 90)
                try:
                    detail = ch.send(job.recipient, timeout)
                    self._finish_job(job, JobStatus.SENT, detail or "Sent")
                    self._sent_times.append(self._clock())
                    self.cb.on_log(f"Sent to {target} {job.recipient.name}".rstrip())
                    tech_failures = 0
                    sent_since_break += 1
                except RecipientFailure as exc:
                    self._finish_job(job, JobStatus.FAILED, str(exc))
                    self.cb.on_log(f"Failed {target}: {exc}")
                    tech_failures = 0
                except Exception as exc:  # noqa: BLE001 - technical failure, counted below
                    msg = str(exc) or exc.__class__.__name__
                    self._finish_job(job, JobStatus.FAILED, msg)
                    self.cb.on_log(f"Failed {target}: {msg}")
                    log.warning("send failed for %s: %s", target, msg)
                    tech_failures += 1
                    limit = int(self.settings.get("auto_pause_failures") or 0)
                    if limit and tech_failures >= limit:
                        tech_failures = 0
                        self.pause(f"{limit} technical failures in a row. Check the "
                                   "connection, then press Resume")
        except Exception as exc:  # noqa: BLE001 - last-resort guard, logged
            log.exception("dispatch worker crashed")
            self.cb.on_log(f"Dispatch error: {exc}")
        finally:
            try:
                ch.end()
            except Exception:  # noqa: BLE001
                log.exception("channel end() failed")
            with self._lock:
                for job in self.jobs:
                    if job.status in (JobStatus.PENDING, JobStatus.SENDING):
                        job.status, job.detail, job.timestamp = (
                            JobStatus.SKIPPED, "Stopped before sending", self._now())
                        self.counts.skipped += 1
                        self.cb.on_job(job)
            self.finished_at = datetime.now()
            self.cb.on_progress(self.counts)
            self.cb.on_wait(0, "")
            c = self.counts
            self._set_state(RunState.FINISHED,
                            f"Sent {c.sent}, Failed {c.failed}, Skipped {c.skipped}")

    # ------------------------------------------------------------- report
    def export_report(self, path) -> Path:
        path = Path(path)
        with self._lock:
            jobs = list(self.jobs)
        ch = self.channel
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["#", "Timestamp", "Channel", "Recipient", "Name", "Var1", "Var2",
                        "Status", "Detail", "Attempts", "Attachment", "Message / Subject"])
            for j in jobs:
                r = j.recipient
                row = [j.index, j.timestamp, ch.name if ch else "", ch.address(r) if ch else "",
                       r.name, r.var1, r.var2, j.status.value, j.detail, j.attempts,
                       ch.attachment_label() if ch else "", j.summary]
                w.writerow([csv_safe(v) for v in row])
        return path
