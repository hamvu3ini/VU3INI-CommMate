"""
email_engine.py - Mail-merge sending for VU3INI CommMate.

* The app talks SMTP itself (smtplib). Nothing else on the PC is used.
* Each recipient gets an individual message: only their own address in To:.
* Outgoing server: Automatic (built-in provider list, optional online lookup
  from Mozilla's ISP database and the domain's MX records) or Manual.
* Sign-in: password / app password, or "Sign in with Microsoft" (OAuth 2.0
  device code + XOAUTH2) for Outlook.com and Microsoft 365, which no longer
  accept plain passwords.
* Optional IMAP: put a copy of every sent mail into the Sent folder when the
  provider doesn't do that by itself.
* TLS certificates are always verified. Passwords and refresh tokens are kept
  with Windows DPAPI (secrets_store), never in plain text.
"""
from __future__ import annotations

import imaplib
import json
import logging
import mimetypes
import re
import smtplib
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

import secrets_store
from config import ACCOUNTS_FILE, atomic_write_text
from contacts import Recipient, render_message, split_addresses

log = logging.getLogger(__name__)

HOST_RE = re.compile(r"^(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*"
                     r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
SECURITY_CHOICES = ("ssl", "starttls", "none")
HTTP_TIMEOUT = 15
MAX_HTTP_BYTES = 256 * 1024
MS_AUTHORITY = "https://login.microsoftonline.com"
MS_SCOPES = "offline_access https://outlook.office.com/SMTP.Send " \
            "https://outlook.office.com/IMAP.AccessAsUser.All"


class EmailError(Exception):
    """Technical / account problem: the run should pause."""


class EmailRecipientError(Exception):
    """Problem with one recipient only: mark failed and continue."""


# =========================================================== provider presets
@dataclass(frozen=True)
class Preset:
    name: str
    smtp_host: str
    smtp_port: int
    smtp_security: str
    imap_host: str = ""
    imap_port: int = 993
    auth: str = "password"            # password | microsoft
    saves_sent: bool = False          # provider stores SMTP mail in Sent by itself
    note: str = ""


GMAIL = Preset("Gmail / Google Workspace", "smtp.gmail.com", 465, "ssl", "imap.gmail.com",
               saves_sent=True,
               note="Use an App Password (Google Account > Security > 2-Step Verification "
                    "> App passwords), not your normal password.")
OUTLOOK = Preset("Outlook.com / Hotmail / Live", "smtp-mail.outlook.com", 587, "starttls",
                 "outlook.office365.com", auth="microsoft", saves_sent=True,
                 note="Microsoft no longer accepts passwords here. Use 'Sign in with "
                      "Microsoft'.")
M365 = Preset("Microsoft 365 (work/school)", "smtp.office365.com", 587, "starttls",
              "outlook.office365.com", auth="microsoft", saves_sent=True,
              note="Use 'Sign in with Microsoft'. Your admin must allow SMTP sending "
                   "(SMTP AUTH) for your mailbox.")
PRESETS: dict[str, Preset] = {
    "gmail.com": GMAIL, "googlemail.com": GMAIL,
    "outlook.com": OUTLOOK, "hotmail.com": OUTLOOK, "live.com": OUTLOOK, "msn.com": OUTLOOK,
    "outlook.in": OUTLOOK, "hotmail.co.uk": OUTLOOK, "live.in": OUTLOOK,
    "yahoo.com": Preset("Yahoo Mail", "smtp.mail.yahoo.com", 465, "ssl",
                        "imap.mail.yahoo.com", saves_sent=True,
                        note="Use an App Password from Yahoo Account Security."),
    "yahoo.co.in": Preset("Yahoo Mail", "smtp.mail.yahoo.com", 465, "ssl",
                          "imap.mail.yahoo.com", saves_sent=True,
                          note="Use an App Password from Yahoo Account Security."),
    "ymail.com": Preset("Yahoo Mail", "smtp.mail.yahoo.com", 465, "ssl",
                        "imap.mail.yahoo.com", saves_sent=True),
    "zoho.com": Preset("Zoho Mail", "smtp.zoho.com", 465, "ssl", "imap.zoho.com",
                       note="If two-factor sign-in is on, use an application-specific password."),
    "zohomail.in": Preset("Zoho Mail (India)", "smtp.zoho.in", 465, "ssl", "imap.zoho.in"),
    "zohomail.com": Preset("Zoho Mail", "smtp.zoho.com", 465, "ssl", "imap.zoho.com"),
    "icloud.com": Preset("iCloud Mail", "smtp.mail.me.com", 587, "starttls", "imap.mail.me.com",
                         note="Use an app-specific password from appleid.apple.com."),
    "me.com": Preset("iCloud Mail", "smtp.mail.me.com", 587, "starttls", "imap.mail.me.com"),
    "mac.com": Preset("iCloud Mail", "smtp.mail.me.com", 587, "starttls", "imap.mail.me.com"),
    "aol.com": Preset("AOL Mail", "smtp.aol.com", 465, "ssl", "imap.aol.com", saves_sent=True,
                      note="Use an app password."),
    "gmx.com": Preset("GMX", "mail.gmx.com", 587, "starttls", "imap.gmx.com"),
    "gmx.net": Preset("GMX", "mail.gmx.net", 587, "starttls", "imap.gmx.net"),
    "yandex.com": Preset("Yandex Mail", "smtp.yandex.com", 465, "ssl", "imap.yandex.com"),
    "fastmail.com": Preset("Fastmail", "smtp.fastmail.com", 465, "ssl", "imap.fastmail.com",
                           note="Use an app password."),
    "proton.me": Preset("Proton Mail (via Proton Mail Bridge)", "127.0.0.1", 1025, "starttls",
                        "127.0.0.1", 1143,
                        note="Proton Mail needs the Proton Mail Bridge app running on this PC."),
    "protonmail.com": Preset("Proton Mail (via Proton Mail Bridge)", "127.0.0.1", 1025,
                             "starttls", "127.0.0.1", 1143),
}
MX_HINTS = [  # MX host suffix -> preset for custom domains hosted by big providers
    ("google.com", GMAIL), ("googlemail.com", GMAIL),
    ("protection.outlook.com", M365), ("outlook.com", M365),
    ("zoho.com", PRESETS["zoho.com"]), ("zoho.in", PRESETS["zohomail.in"]),
    ("yahoodns.net", PRESETS["yahoo.com"]),
]


# =========================================================== account
@dataclass
class EmailAccount:
    email: str = ""
    display_name: str = ""
    reply_to: str = ""
    mode: str = "automatic"           # automatic | manual
    provider: str = ""
    auth: str = "password"            # password | microsoft | none
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_security: str = "ssl"
    username: str = ""
    remember_password: bool = True
    imap_enabled: bool = False
    imap_host: str = ""
    imap_port: int = 993
    imap_security: str = "ssl"        # ssl | starttls
    sent_folder: str = ""             # "" = detect automatically
    provider_saves_sent: bool = False
    ms_client_id: str = ""
    ms_tenant: str = "common"
    # never written to disk in clear text
    password: str = field(default="", repr=False)
    ms_refresh_token: str = field(default="", repr=False)
    ms_access_token: str = field(default="", repr=False)
    ms_token_expiry: float = 0.0

    @property
    def domain(self) -> str:
        return self.email.rpartition("@")[2].lower()

    def problems(self) -> list[str]:
        out = []
        from contacts import normalize_email
        if normalize_email(self.email)[1]:
            out.append("Enter a valid sender email address.")
        if self.reply_to and normalize_email(self.reply_to)[1]:
            out.append("The Reply-To address is not valid.")
        if not HOST_RE.match(self.smtp_host or ""):
            out.append("Enter a valid outgoing (SMTP) server name.")
        if not (1 <= int(self.smtp_port or 0) <= 65535):
            out.append("The SMTP port must be between 1 and 65535.")
        if self.smtp_security not in SECURITY_CHOICES:
            out.append("Choose SSL/TLS, STARTTLS or None for the SMTP connection.")
        if self.smtp_security == "none" and self.auth != "none":
            out.append("A password can only be sent over an encrypted connection. Choose "
                       "SSL/TLS or STARTTLS, or 'No sign-in' for an internal relay.")
        if any(c in (self.display_name or "") for c in "\r\n"):
            out.append("The display name contains a line break.")
        if self.auth == "microsoft" and not re.fullmatch(r"[0-9a-fA-F-]{36}", self.ms_client_id or ""):
            out.append("Microsoft sign-in needs an Application (client) ID. See Help > "
                       "Email > Microsoft accounts.")
        if self.imap_enabled:
            if not HOST_RE.match(self.imap_host or ""):
                out.append("Enter a valid IMAP server name or switch off 'Save copy to Sent'.")
            if not (1 <= int(self.imap_port or 0) <= 65535):
                out.append("The IMAP port must be between 1 and 65535.")
        return out


class AccountStore:
    """Loads/saves the sender account. Secrets are DPAPI-encrypted on disk."""

    def __init__(self, path: Path = ACCOUNTS_FILE):
        self.path = path

    SECRET_KEYS = ("password", "ms_refresh_token")

    @staticmethod
    def _token(data: dict, key: str) -> str:
        return data.get(key + "_secret") or data.get(key + "_dpapi", "")   # _dpapi = v1.0.0 files

    def load(self) -> EmailAccount:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return EmailAccount()
        acc = EmailAccount()
        for k, v in data.items():
            if k in ("password", "ms_refresh_token", "ms_access_token"):
                continue
            if hasattr(acc, k) and isinstance(v, type(getattr(acc, k))):
                setattr(acc, k, v)
        for key in self.SECRET_KEYS:
            token = self._token(data, key)
            if token:
                try:
                    setattr(acc, key, secrets_store.load(token))
                except secrets_store.SecretStoreError as exc:
                    log.warning("Could not read saved %s: %s", key, exc)
        return acc

    def save(self, acc: EmailAccount) -> list[str]:
        """Returns warnings (e.g. secrets could not be stored)."""
        try:
            old = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = {}
        data = asdict(acc)
        for key in ("password", "ms_refresh_token", "ms_access_token", "ms_token_expiry"):
            data.pop(key, None)
        warnings = []
        secrets = {"password": acc.password if acc.remember_password else "",
                   "ms_refresh_token": acc.ms_refresh_token}
        for key, value in secrets.items():
            old_token = self._token(old, key)
            if not value:
                secrets_store.delete(old_token)
                continue
            try:
                data[key + "_secret"] = secrets_store.store(f"{acc.email}:{key}", value)
            except secrets_store.SecretStoreError as exc:
                warnings.append(str(exc) + " It is kept only until you close the app.")
        atomic_write_text(self.path, json.dumps(data, indent=2))
        return warnings

    def forget_secrets(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for key in self.SECRET_KEYS:
            secrets_store.delete(self._token(data, key))
            data.pop(key + "_secret", None)
            data.pop(key + "_dpapi", None)
        atomic_write_text(self.path, json.dumps(data, indent=2))


# =========================================================== auto configuration
def _http_get(url: str, allowed_host: str, data: dict | None = None) -> bytes:
    """Small HTTPS helper with a fixed host allow-list, timeout and size cap."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname != allowed_host:
        raise EmailError("Refusing to contact an unexpected host.")
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers={"User-Agent": "VU3INI-CommMate"})  # noqa: S310
    ctx = ssl.create_default_context()
    try:
        # https scheme and fixed host verified above (SSRF/file: not possible)
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT, context=ctx) as resp:  # nosec B310  # noqa: S310
            return resp.read(MAX_HTTP_BYTES + 1)[:MAX_HTTP_BYTES]
    except urllib.error.HTTPError as exc:
        payload = exc.read(MAX_HTTP_BYTES)
        raise _HTTPStatus(exc.code, payload) from exc
    except (urllib.error.URLError, socket.timeout, OSError) as exc:
        raise EmailError(f"No internet connection or the service did not answer ({exc.__class__.__name__}).") from exc


class _HTTPStatus(Exception):
    def __init__(self, code: int, payload: bytes):
        super().__init__(f"HTTP {code}")
        self.code = code
        self.payload = payload


def _ispdb_lookup(domain: str) -> Preset | None:
    """Mozilla Thunderbird ISP database (online, optional)."""
    try:
        xml = _http_get(f"https://autoconfig.thunderbird.net/v1.1/{urllib.parse.quote(domain)}",
                        "autoconfig.thunderbird.net")
    except (_HTTPStatus, EmailError):
        return None
    if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
        return None                    # never parse DTDs/entities from the network
    try:
        root = ET.fromstring(xml)      # nosec B314 - DTDs rejected above, size capped
    except ET.ParseError:
        return None
    smtp = imap = None
    for srv in root.iter("outgoingServer"):
        if srv.get("type") == "smtp" and smtp is None:
            smtp = srv
    for srv in root.iter("incomingServer"):
        if srv.get("type") == "imap" and imap is None:
            imap = srv
    if smtp is None:
        return None

    def txt(node, tag, default=""):
        el = node.find(tag) if node is not None else None
        return (el.text or "").strip() if el is not None and el.text else default

    sock = txt(smtp, "socketType", "SSL").upper()
    host = txt(smtp, "hostname").replace("%EMAILDOMAIN%", domain)
    if not HOST_RE.match(host):
        return None
    try:
        port = int(txt(smtp, "port", "465"))
        imap_port = int(txt(imap, "port", "993"))
    except ValueError:
        return None
    oauth = any((a.text or "").strip().upper() == "OAUTH2" for a in smtp.iter("authentication"))
    imap_host = txt(imap, "hostname").replace("%EMAILDOMAIN%", domain)
    name = txt(root.find("emailProvider"), "displayName", domain) if root.find("emailProvider") is not None else domain
    return Preset(name, host, port, "ssl" if sock == "SSL" else "starttls",
                  imap_host if HOST_RE.match(imap_host) else "", imap_port,
                  auth="password", note="Found in Mozilla's ISP database." +
                  (" This provider prefers OAuth sign-in; an app password may be needed." if oauth else ""))


def _mx_lookup(domain: str) -> Preset | None:
    try:
        import dns.resolver
        answers = dns.resolver.resolve(domain, "MX", lifetime=8)
    except Exception:            # dnspython raises many types; any failure = no hint
        return None
    hosts = sorted((r.preference, str(r.exchange).rstrip(".").lower()) for r in answers)
    for _, mx in hosts:
        for suffix, preset in MX_HINTS:
            if mx == suffix or mx.endswith("." + suffix):
                return preset
    return None


def autodetect(email: str, online: bool = True) -> tuple[Preset | None, str]:
    """Return (preset, how-it-was-found). Never raises."""
    domain = email.rpartition("@")[2].lower().strip()
    if not domain or not HOST_RE.match(domain):
        return None, "The email address has no valid domain."
    if domain in PRESETS:
        return PRESETS[domain], "built-in provider list"
    if not online:
        return None, "Not in the built-in list. Turn on online lookup or use Manual."
    p = _mx_lookup(domain)
    if p:
        return p, "the domain's mail (MX) records"
    p = _ispdb_lookup(domain)
    if p:
        return p, "Mozilla's ISP database"
    return Preset(f"{domain} (guessed)", f"mail.{domain}", 465, "ssl", f"mail.{domain}",
                  note="Guessed. Use 'Test connection' and switch to Manual if it fails."), \
        "a guess (mail.<domain>)"


def apply_preset(acc: EmailAccount, p: Preset) -> None:
    acc.provider = p.name
    acc.smtp_host, acc.smtp_port, acc.smtp_security = p.smtp_host, p.smtp_port, p.smtp_security
    acc.imap_host, acc.imap_port, acc.imap_security = p.imap_host, p.imap_port, "ssl"
    acc.auth = p.auth
    acc.provider_saves_sent = p.saves_sent
    if p is M365 or (p is OUTLOOK):
        acc.ms_tenant = "consumers" if p is OUTLOOK else "organizations"
    if not acc.username:
        acc.username = acc.email


# =========================================================== Microsoft OAuth
class MicrosoftAuth:
    """OAuth 2.0 device-code sign-in for SMTP/IMAP XOAUTH2."""

    def __init__(self, acc: EmailAccount):
        self.acc = acc
        tenant = acc.ms_tenant if acc.ms_tenant in ("common", "consumers", "organizations") \
            else "common"
        self.base = f"{MS_AUTHORITY}/{tenant}/oauth2/v2.0"

    def _post(self, endpoint: str, data: dict) -> dict:
        try:
            raw = _http_get(f"{self.base}/{endpoint}", "login.microsoftonline.com", data)
        except _HTTPStatus as exc:
            try:
                return json.loads(exc.payload.decode("utf-8", "replace"))
            except ValueError:
                raise EmailError(f"Microsoft sign-in failed (HTTP {exc.code}).") from exc
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise EmailError("Microsoft returned an unreadable answer.") from exc

    def start_device_flow(self) -> dict:
        res = self._post("devicecode", {"client_id": self.acc.ms_client_id, "scope": MS_SCOPES})
        if "device_code" not in res:
            raise EmailError("Microsoft sign-in could not start: " +
                             str(res.get("error_description") or res.get("error") or "unknown")[:300])
        return res

    def poll(self, flow: dict, cancel: threading.Event) -> None:
        interval = max(2, int(flow.get("interval", 5)))
        deadline = time.monotonic() + min(900, int(flow.get("expires_in", 900)))
        while time.monotonic() < deadline:
            if cancel.wait(interval):
                raise EmailError("Sign-in cancelled.")
            res = self._post("token", {"grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                                       "client_id": self.acc.ms_client_id,
                                       "device_code": flow["device_code"]})
            err = res.get("error")
            if not err:
                self._store(res)
                return
            if err == "authorization_pending":
                continue
            if err == "slow_down":
                interval += 5
                continue
            raise EmailError("Microsoft sign-in failed: " +
                             str(res.get("error_description") or err)[:300])
        raise EmailError("The sign-in code expired. Try again.")

    def _store(self, res: dict) -> None:
        self.acc.ms_access_token = res.get("access_token", "")
        if res.get("refresh_token"):
            self.acc.ms_refresh_token = res["refresh_token"]
        self.acc.ms_token_expiry = time.time() + int(res.get("expires_in", 3600)) - 120

    def access_token(self) -> str:
        if self.acc.ms_access_token and time.time() < self.acc.ms_token_expiry:
            return self.acc.ms_access_token
        if not self.acc.ms_refresh_token:
            raise EmailError("Not signed in to Microsoft. Use 'Sign in with Microsoft'.")
        res = self._post("token", {"grant_type": "refresh_token",
                                   "client_id": self.acc.ms_client_id,
                                   "refresh_token": self.acc.ms_refresh_token,
                                   "scope": MS_SCOPES})
        if res.get("error"):
            self.acc.ms_refresh_token = ""
            raise EmailError("Microsoft sign-in has expired. Sign in again.")
        self._store(res)
        return self.acc.ms_access_token


def xoauth2_string(user: str, token: str) -> str:
    return f"user={user}\x01auth=Bearer {token}\x01\x01"


# =========================================================== message building
def _clean_header(value: str) -> str:
    return re.sub(r"[\r\n\t]+", " ", value or "").strip()


def _resolve_attachment(name: str, base_dir: Path) -> Path:
    """Per-recipient attachment must be a file inside the attachments folder."""
    if not name:
        raise EmailRecipientError("Empty attachment name.")
    base = base_dir.resolve()
    candidate = (base / name).resolve()
    if candidate != base and base not in candidate.parents:
        raise EmailRecipientError(f"Attachment '{name}' is outside the attachments folder.")
    if not candidate.is_file():
        raise EmailRecipientError(f"Attachment '{name}' was not found in {base}.")
    return candidate


@dataclass
class EmailTemplate:
    subject: str
    body_html: str = ""               # "" = plain text only
    body_text: str = ""
    attachments: list = field(default_factory=list)   # common files for everyone
    attachments_dir: str = ""         # base folder for per-recipient attachments
    plain_alternative: bool = True
    optout_footer: bool = False
    optout_text: str = ""
    list_unsubscribe: bool = True
    max_attachment_mb: int = 20


def build_message(acc: EmailAccount, tpl: EmailTemplate, rec: Recipient) -> tuple[EmailMessage, list[str]]:
    """Return (message, all envelope recipients). Raises EmailRecipientError."""
    if not rec.email_valid:
        raise EmailRecipientError(rec.email_error or "Invalid email address")
    cc, bad_cc = split_addresses(rec.cc)
    bcc, bad_bcc = split_addresses(rec.bcc)
    if bad_cc or bad_bcc:
        raise EmailRecipientError("Invalid CC/BCC address: " + ", ".join(bad_cc + bad_bcc)[:200])

    msg = EmailMessage()
    msg["From"] = formataddr((_clean_header(acc.display_name), acc.email))
    msg["To"] = formataddr((_clean_header(rec.name), rec.email))
    if cc:
        msg["Cc"] = ", ".join(cc)
    if acc.reply_to:
        msg["Reply-To"] = acc.reply_to
    subject = _clean_header(render_message(tpl.subject, rec))
    if not subject:
        raise EmailRecipientError("The subject is empty for this recipient.")
    msg["Subject"] = subject[:900]
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=acc.domain or None)
    msg["X-Mailer"] = "VU3INI CommMate"
    if tpl.list_unsubscribe:
        msg["List-Unsubscribe"] = f"<mailto:{acc.reply_to or acc.email}?subject=unsubscribe>"

    text = render_message(tpl.body_text, rec)
    footer_txt = ("\n\n--\n" + tpl.optout_text) if tpl.optout_footer and tpl.optout_text else ""
    if tpl.body_html:
        html_body = render_message(tpl.body_html, rec, html_escape=True)
        if footer_txt:
            import html as _h
            footer_html = ('<p style="color:#667781;font-size:9pt;margin-top:18px">'
                           + _h.escape(tpl.optout_text) + "</p>")
            html_body = html_body.replace("</body>", footer_html + "</body>") \
                if "</body>" in html_body else html_body + footer_html
        if tpl.plain_alternative:
            msg.set_content((text or " ") + footer_txt)
            msg.add_alternative(html_body, subtype="html")
        else:
            msg.set_content(html_body, subtype="html")
    else:
        if not text.strip():
            raise EmailRecipientError("The message body is empty.")
        msg.set_content(text + footer_txt)

    files = [Path(p) for p in tpl.attachments]
    if rec.attachment:
        files.append(_resolve_attachment(rec.attachment, Path(tpl.attachments_dir or ".")))
    total = 0
    for f in files:
        if not f.is_file():
            raise EmailError(f"Attachment not found: {f.name}")
        size = f.stat().st_size
        total += size
        if total > tpl.max_attachment_mb * 1024 * 1024:
            raise EmailRecipientError(f"Attachments exceed {tpl.max_attachment_mb} MB.")
        ctype, _ = mimetypes.guess_type(f.name)
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(f.read_bytes(), maintype=maintype, subtype=subtype, filename=f.name)
    return msg, [rec.email] + cc + bcc


# =========================================================== sending session
class EmailSession:
    """Keeps one SMTP (and optionally one IMAP) connection open for a run."""

    def __init__(self, acc: EmailAccount, timeout: float = 60):
        self.acc = acc
        self.timeout = timeout
        self.smtp: smtplib.SMTP | None = None
        self.imap: imaplib.IMAP4 | None = None
        self.sent_folder = acc.sent_folder
        self._ms = MicrosoftAuth(acc) if acc.auth == "microsoft" else None
        self.save_sent = acc.imap_enabled and not acc.provider_saves_sent

    # ---------------------------------------------------------------- SMTP
    @staticmethod
    def _ctx() -> ssl.SSLContext:
        return ssl.create_default_context()

    def _helo_name(self) -> str:
        name = socket.gethostname() or "localhost"
        return name if name.isascii() and HOST_RE.match(name) else "localhost"

    def connect(self) -> None:
        problems = self.acc.problems()
        if problems:
            raise EmailError(problems[0])
        a = self.acc
        try:
            if a.smtp_security == "ssl":
                s = smtplib.SMTP_SSL(a.smtp_host, a.smtp_port, local_hostname=self._helo_name(),
                                     timeout=self.timeout, context=self._ctx())
            else:
                s = smtplib.SMTP(a.smtp_host, a.smtp_port, local_hostname=self._helo_name(),
                                 timeout=self.timeout)
                s.ehlo()
                if a.smtp_security == "starttls":
                    if not s.has_extn("starttls"):
                        s.close()
                        raise EmailError("The server does not offer STARTTLS. Try SSL/TLS "
                                         "on port 465.")
                    s.starttls(context=self._ctx())
                    s.ehlo()
            try:
                self._login(s)
            except smtplib.SMTPServerDisconnected as exc:
                raise EmailError("The server closed the connection during sign-in. Check the "
                                 "user name and password (Gmail and Yahoo need an App "
                                 "Password).") from exc
        except EmailError:
            raise
        except smtplib.SMTPAuthenticationError as exc:
            raise EmailError("Sign-in was refused by the mail server. Check the user name and "
                             "password (Gmail and Yahoo need an App Password). "
                             f"[{exc.smtp_code}]") from exc
        except ssl.SSLCertVerificationError as exc:
            raise EmailError("The server's security certificate could not be verified. "
                             "Check the server name.") from exc
        except (ssl.SSLError, smtplib.SMTPException) as exc:
            raise EmailError(f"Mail server error: {str(exc)[:200]}") from exc
        except socket.gaierror as exc:
            raise EmailError(f"Server '{a.smtp_host}' was not found. Check the name and your "
                             "internet connection.") from exc
        except (TimeoutError, socket.timeout) as exc:
            raise EmailError("The mail server did not answer in time. The port may be "
                             "blocked by your network.") from exc
        except OSError as exc:
            raise EmailError(f"Could not connect to {a.smtp_host}:{a.smtp_port} "
                             f"({exc.__class__.__name__}).") from exc
        self.smtp = s

    def _login(self, s: smtplib.SMTP) -> None:
        a = self.acc
        if a.auth == "none":
            return
        if a.auth == "microsoft":
            token = self._ms.access_token()
            s.auth("XOAUTH2", lambda challenge=None: xoauth2_string(a.username or a.email, token),
                   initial_response_ok=True)
            return
        if not a.password:
            raise EmailError("No password saved. Enter it in the Email account settings.")
        s.login(a.username or a.email, a.password)

    def ensure(self) -> None:
        if self.smtp is not None:
            try:
                code, _ = self.smtp.noop()
                if code == 250:
                    return
            except (smtplib.SMTPException, OSError):
                pass
            self.close_smtp()
        self.connect()

    def send(self, msg: EmailMessage, rcpts: list[str]) -> str:
        self.ensure()
        try:
            refused = self.smtp.send_message(msg, from_addr=self.acc.email, to_addrs=rcpts)
        except smtplib.SMTPRecipientsRefused as exc:
            first = next(iter(exc.recipients.values()), (0, b""))
            raise EmailRecipientError(f"Address refused by the server [{first[0]}]: "
                                      f"{first[1].decode('utf-8', 'replace')[:150]}") from exc
        except smtplib.SMTPSenderRefused as exc:
            raise EmailError(f"The server refused the sender address [{exc.smtp_code}].") from exc
        except smtplib.SMTPDataError as exc:
            raw = exc.smtp_error
            text = raw.decode("utf-8", "replace")[:200] if isinstance(raw, bytes) else str(raw)[:200]
            account_level = any(w in text.lower() for w in
                                ("limit", "quota", "rate", "spam", "policy", "suspend", "blocked"))
            if exc.smtp_code < 500 or account_level:
                # temporary failure or a sending limit: pause the whole run
                raise EmailError(f"The server refused the message [{exc.smtp_code}]: {text}") from exc
            raise EmailRecipientError(f"Rejected [{exc.smtp_code}]: {text}") from exc
        except (smtplib.SMTPServerDisconnected, smtplib.SMTPResponseException, OSError) as exc:
            self.close_smtp()
            raise EmailError(f"Connection to the mail server was lost ({exc.__class__.__name__}).") from exc
        detail = "Sent"
        if refused:
            detail = "Sent; refused for: " + ", ".join(refused)[:150]
        if self.save_sent:
            detail += self._save_copy(msg)
        return detail

    # ---------------------------------------------------------------- IMAP
    def _imap_connect(self) -> None:
        a = self.acc
        if a.imap_security == "ssl":
            m = imaplib.IMAP4_SSL(a.imap_host, a.imap_port, ssl_context=self._ctx(),
                                  timeout=self.timeout)
        else:
            m = imaplib.IMAP4(a.imap_host, a.imap_port, timeout=self.timeout)
            m.starttls(ssl_context=self._ctx())
        if a.auth == "microsoft":
            token = self._ms.access_token()
            m.authenticate("XOAUTH2", lambda _c: xoauth2_string(a.username or a.email, token).encode())
        else:
            m.login(a.username or a.email, a.password)
        self.imap = m
        if not self.sent_folder:
            self.sent_folder = self._find_sent()

    def _find_sent(self) -> str:
        typ, data = self.imap.list()
        names = []
        for raw in data or []:
            line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
            m = re.match(r'\((?P<flags>[^)]*)\)\s+(?:"[^"]*"|NIL)\s+(?P<name>.+)$', line)
            if not m:
                continue
            name = m.group("name").strip()
            if "\\Sent" in m.group("flags"):
                return name
            names.append(name)
        for guess in ('"Sent"', '"Sent Items"', '"Sent Messages"', '"INBOX.Sent"', "Sent",
                      '"[Gmail]/Sent Mail"'):
            if guess in names:
                return guess
        return '"Sent"'

    def _save_copy(self, msg: EmailMessage) -> str:
        try:
            if self.imap is None:
                self._imap_connect()
            typ, _ = self.imap.append(self.sent_folder, "(\\Seen)",
                                      imaplib.Time2Internaldate(time.time()), msg.as_bytes())
            return "; copy saved in Sent" if typ == "OK" else "; copy to Sent failed"
        except (imaplib.IMAP4.error, OSError, ssl.SSLError, EmailError) as exc:
            log.warning("IMAP save failed: %s", exc)
            self.close_imap()
            return "; copy to Sent failed"

    # ---------------------------------------------------------------- tests
    def test(self) -> str:
        self.connect()
        lines = [f"SMTP OK: {self.acc.smtp_host}:{self.acc.smtp_port} "
                 f"({self.acc.smtp_security.upper()}), signed in as "
                 f"{self.acc.username or self.acc.email}." if self.acc.auth != "none"
                 else f"SMTP OK: {self.acc.smtp_host}:{self.acc.smtp_port} (no sign-in)."]
        if self.acc.imap_enabled:
            try:
                self._imap_connect()
                lines.append(f"IMAP OK: Sent folder is {self.sent_folder}.")
            except (imaplib.IMAP4.error, OSError, ssl.SSLError) as exc:
                lines.append(f"IMAP failed: {str(exc)[:150]}")
        self.close()
        return "\n".join(lines)

    def close_smtp(self) -> None:
        if self.smtp is not None:
            try:
                self.smtp.quit()
            except (smtplib.SMTPException, OSError):
                try:
                    self.smtp.close()
                except OSError:
                    pass
        self.smtp = None

    def close_imap(self) -> None:
        if self.imap is not None:
            try:
                self.imap.logout()
            except (imaplib.IMAP4.error, OSError):
                pass
        self.imap = None

    def close(self) -> None:
        self.close_smtp()
        self.close_imap()

