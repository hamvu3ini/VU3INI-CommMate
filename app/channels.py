"""channels.py - WhatsApp and Email adapters for the shared dispatch queue."""
from __future__ import annotations

from pathlib import Path

from contacts import Recipient, render_message
from email_engine import (EmailAccount, EmailError, EmailRecipientError, EmailSession,
                          EmailTemplate, build_message)
from queue_manager import Channel, RecipientFailure
from whatsapp_engine import EngineError, RecipientError


class WhatsAppChannel(Channel):
    name = "WhatsApp"
    settings_prefix = ""
    per_hour_key = ""

    def __init__(self, engine, template: str, attachment: str | None):
        self.engine = engine
        self.template = template
        self.attachment = attachment

    def ready(self) -> bool:
        return self.engine.connected

    def not_ready_reason(self) -> str:
        return "WhatsApp is not connected"

    def key(self, rec: Recipient) -> str:
        return rec.e164

    def check(self, rec: Recipient) -> str:
        if not rec.valid:
            return f"Invalid number: {rec.error}"
        if not render_message(self.template, rec).strip() and not self.attachment:
            return "Empty message"
        return ""

    def summary(self, rec: Recipient) -> str:
        return render_message(self.template, rec)

    def address(self, rec: Recipient) -> str:
        return rec.e164 or rec.raw

    def attachment_label(self) -> str:
        return Path(self.attachment).name if self.attachment else ""

    def send(self, rec: Recipient, timeout: float) -> str:
        fut = self.engine.send_message(rec.digits, render_message(self.template, rec),
                                       self.attachment, timeout)
        try:
            return fut.result(timeout=timeout + 90)
        except RecipientError as exc:
            raise RecipientFailure(str(exc)) from exc
        except EngineError:
            raise


class EmailChannel(Channel):
    name = "Email"
    settings_prefix = "email_"
    per_hour_key = "email_per_hour"

    def __init__(self, account: EmailAccount, template: EmailTemplate, timeout: float = 60,
                 session_factory=EmailSession):
        self.account = account
        self.template = template
        self.timeout = timeout
        self._factory = session_factory
        self.session: EmailSession | None = None
        self._broken = ""

    def ready(self) -> bool:
        if self.account.problems():
            return False
        if self._broken and self.session is not None:
            try:                              # retried when the user presses Resume
                self.session.close()
                self.session.connect()
                self._broken = ""
            except EmailError as exc:
                self._broken = str(exc)
        return not self._broken

    def not_ready_reason(self) -> str:
        probs = self.account.problems()
        return probs[0] if probs else (self._broken or "Email account not ready")

    def key(self, rec: Recipient) -> str:
        return rec.email.lower() if rec.email_valid else ""

    def check(self, rec: Recipient) -> str:
        if not rec.email_valid:
            return f"Invalid email: {rec.email_error}"
        return ""

    def summary(self, rec: Recipient) -> str:
        return render_message(self.template.subject, rec)

    def address(self, rec: Recipient) -> str:
        return rec.email

    def attachment_label(self) -> str:
        return ", ".join(Path(p).name for p in self.template.attachments)

    def begin(self) -> None:
        self._broken = ""
        self.session = self._factory(self.account, self.timeout)
        try:
            self.session.connect()
        except EmailError as exc:
            self._broken = str(exc)
            raise

    def send(self, rec: Recipient, timeout: float) -> str:
        try:
            msg, rcpts = build_message(self.account, self.template, rec)
        except EmailRecipientError as exc:
            raise RecipientFailure(str(exc)) from exc
        try:
            return self.session.send(msg, rcpts)
        except EmailRecipientError as exc:
            raise RecipientFailure(str(exc)) from exc
        except EmailError:
            # Let the queue count a technical failure; the next send reconnects.
            raise

    def end(self) -> None:
        if self.session:
            self.session.close()
