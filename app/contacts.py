"""
contacts.py - Recipient model, phone and email validation, CSV/Excel import
and merge-tag rendering.

Merge tags
----------
{Name} {Var1} {Var2} {Phone} {Email} are always available. Every other column
header in an imported sheet becomes a tag too: a column "Room No" is {Room_No}.
Tags are case-insensitive. {Name|friend} prints "friend" when Name is empty.
"""
from __future__ import annotations

import csv
import html
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

import phonenumbers

MAX_IMPORT_BYTES = 50 * 1024 * 1024      # 50 MB sheet
MAX_ROWS = 100_000
MAX_CELL = 2_000                          # characters kept per cell

HEADER_ALIASES = {
    "phone": {"phone", "phone number", "mobile", "mobile number", "number", "whatsapp",
              "whatsapp number", "contact", "contact number", "msisdn", "cell"},
    "email": {"email", "e-mail", "email address", "e-mail address", "mail", "email id",
              "mail id"},
    "name": {"name", "full name", "contact name", "recipient", "recipient name"},
    "var1": {"var1", "var 1", "variable1", "variable 1", "ver1", "ver 1"},
    "var2": {"var2", "var 2", "variable2", "variable 2", "ver2", "ver 2"},
    "cc": {"cc"},
    "bcc": {"bcc"},
    "attachment": {"attachment", "attachments", "file", "attachment file"},
}
BASE_TAGS = {"name", "var1", "var2", "phone", "email"}
TAG_RE = re.compile(r"\{\s*([A-Za-z][A-Za-z0-9_]*)\s*(?:\|([^{}\n]*))?\}")
EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+(?:[A-Za-z]{2,63}|xn--[A-Za-z0-9-]{1,59})$")


def tag_key(header: str) -> str:
    """Column header -> merge-tag name: 'Room No.' -> 'room_no'."""
    key = re.sub(r"[^A-Za-z0-9]+", "_", str(header).strip()).strip("_").lower()
    if key and key[0].isdigit():
        key = "c_" + key
    return key


@dataclass
class Recipient:
    raw: str = ""            # phone as entered
    name: str = ""
    var1: str = ""
    var2: str = ""
    e164: str = ""           # +919876543210
    valid: bool = False      # phone usable for WhatsApp
    error: str = ""
    email: str = ""
    email_valid: bool = False
    email_error: str = ""
    cc: str = ""
    bcc: str = ""
    attachment: str = ""     # per-recipient file name (inside the attachments folder)
    source: str = "manual"
    fields: dict = field(default_factory=dict)   # extra columns: tag -> value

    @property
    def digits(self) -> str:
        return self.e164.lstrip("+")

    def pretty(self) -> str:
        if not self.valid:
            return self.raw
        try:
            return phonenumbers.format_number(phonenumbers.parse(self.e164),
                                              phonenumbers.PhoneNumberFormat.INTERNATIONAL)
        except phonenumbers.NumberParseException:
            return self.e164

    def tag_values(self) -> dict:
        values = {k: str(v) for k, v in self.fields.items()}
        values.update({"name": self.name, "var1": self.var1, "var2": self.var2,
                       "phone": self.e164 or self.raw, "email": self.email})
        return values

    def label(self) -> str:
        who = self.name or "(no name)"
        target = self.email if self.email else self.pretty()
        return f"{who} - {target}" if target else who


def clean_cell(value) -> str:
    """Excel stores numbers as floats (9.19876543210E11): undo that, trim, cap."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    return str(value).strip()[:MAX_CELL]


# ------------------------------------------------------------------ validation
def normalize_phone(raw, default_region: str = "IN") -> tuple[str, str]:
    """Return (e164, error). error is "" when the number is valid."""
    s = clean_cell(raw)
    if not s:
        return "", "Empty number"
    s = re.sub(r"[\s\-(). ]", "", s)
    if s.startswith("00"):
        s = "+" + s[2:]
    if not re.fullmatch(r"\+?\d{5,16}", s):
        return "", "Contains invalid characters"
    try:
        num = phonenumbers.parse(s, None if s.startswith("+") else default_region)
    except phonenumbers.NumberParseException as exc:
        return "", f"Unparseable ({exc.error_type})"
    if not phonenumbers.is_valid_number(num):
        if not s.startswith("+"):
            try:
                alt = phonenumbers.parse("+" + s, None)
            except phonenumbers.NumberParseException:
                return "", "Invalid number for country"
            if not phonenumbers.is_valid_number(alt):
                return "", "Invalid number for country"
            num = alt
        else:
            return "", "Invalid number for country"
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164), ""


def normalize_email(raw) -> tuple[str, str]:
    """Return (address, error). Rejects anything that could inject headers."""
    s = clean_cell(raw)
    if not s:
        return "", "Empty address"
    if any(c in s for c in "\r\n\t,;<>\"\\ ") or len(s) > 254:
        return "", "Invalid characters or too long"
    if s.lower().startswith("mailto:"):
        s = s[7:]
    local, _, domain = s.rpartition("@")
    if not local or len(local) > 64:
        return "", "Invalid address"
    try:
        domain_ascii = domain.encode("idna").decode("ascii")
    except UnicodeError:
        return "", "Invalid domain"
    addr = f"{local}@{domain_ascii.lower()}"
    if ".." in addr or not EMAIL_RE.match(addr):
        return "", "Invalid address"
    return addr, ""


def split_addresses(text: str) -> tuple[list[str], list[str]]:
    """'a@x.com; b@y.org' -> (valid list, invalid list) for CC/BCC cells."""
    good, bad = [], []
    for part in re.split(r"[;,]", text or ""):
        part = part.strip()
        if not part:
            continue
        addr, err = normalize_email(part)
        (bad if err else good).append(part if err else addr)
    return good, bad


def make_recipient(raw="", name="", var1="", var2="", region="IN", source="manual", *,
                   email="", cc="", bcc="", attachment="", fields=None) -> Recipient:
    rec = Recipient(raw=clean_cell(raw), name=clean_cell(name), var1=clean_cell(var1),
                    var2=clean_cell(var2), cc=clean_cell(cc), bcc=clean_cell(bcc),
                    attachment=clean_cell(attachment), source=source,
                    fields={k: clean_cell(v) for k, v in (fields or {}).items()})
    rec.e164, rec.error = normalize_phone(rec.raw, region)
    rec.valid = not rec.error
    rec.email = clean_cell(email)
    if rec.email:
        norm, rec.email_error = normalize_email(rec.email)
        rec.email_valid = not rec.email_error
        if rec.email_valid:
            rec.email = norm
    else:
        rec.email_error = "No email address"
    return rec


def revalidate(rec: Recipient, region: str) -> Recipient:
    return make_recipient(rec.raw, rec.name, rec.var1, rec.var2, region, rec.source,
                          email=rec.email, cc=rec.cc, bcc=rec.bcc,
                          attachment=rec.attachment, fields=rec.fields)


# ------------------------------------------------------------------ import
def _rows_from_csv(path: Path) -> list[list]:
    raw = path.read_bytes()
    text = None
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("Unknown text encoding.")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = []
    for i, row in enumerate(csv.reader(io.StringIO(text), dialect)):
        if i > MAX_ROWS:
            break
        rows.append(row)
    return rows


def _rows_from_xlsx(path: Path) -> list[list]:
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = []
        for i, r in enumerate(wb.worksheets[0].iter_rows(values_only=True)):
            if i > MAX_ROWS:
                break
            rows.append(list(r))
        return rows
    finally:
        wb.close()


def load_recipients(path, region: str = "IN") -> tuple[list[Recipient], list[str]]:
    """Read a .csv/.xlsx file. Returns (recipients, warnings)."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in (".csv", ".xlsx", ".xlsm"):
        raise ValueError("Unsupported file type. Use .csv or .xlsx")
    if path.stat().st_size > MAX_IMPORT_BYTES:
        raise ValueError("The file is larger than 50 MB.")
    try:
        rows = _rows_from_csv(path) if ext == ".csv" else _rows_from_xlsx(path)
    except (OSError, ValueError, KeyError) as exc:
        raise ValueError(f"The file could not be read ({exc.__class__.__name__}).") from exc
    except Exception as exc:  # openpyxl raises zipfile/xml errors on corrupt files
        raise ValueError("The file is damaged or not a real Excel workbook.") from exc

    rows = [r for r in rows if any(clean_cell(c) for c in r)]
    if not rows:
        raise ValueError("The file is empty.")

    headers = [clean_cell(h) for h in rows[0]]
    mapping: dict[str, int] = {}
    for idx, h in enumerate(headers):
        low = h.lower().strip()
        for fname, aliases in HEADER_ALIASES.items():
            if low in aliases and fname not in mapping:
                mapping[fname] = idx
    warnings: list[str] = []
    if "phone" in mapping or "email" in mapping:
        body = rows[1:]
        extra_cols = {idx: tag_key(h) for idx, h in enumerate(headers)
                      if idx not in mapping.values() and tag_key(h)}
    else:
        body = rows
        first = clean_cell(rows[0][0]) if rows[0] else ""
        if "@" in first:
            mapping = {"email": 0, "name": 1, "var1": 2, "var2": 3}
            warnings.append("No header row found: assumed columns Email, Name, Var1, Var2.")
        else:
            mapping = {"phone": 0, "name": 1, "var1": 2, "var2": 3}
            warnings.append("No header row found: assumed columns Phone, Name, Var1, Var2.")
        extra_cols = {}
    if len(rows) > MAX_ROWS:
        warnings.append(f"Only the first {MAX_ROWS} rows were read.")

    def cell(row, key):
        i = mapping.get(key)
        return row[i] if i is not None and i < len(row) else ""

    out = []
    for row in body:
        extra = {tag: row[i] for i, tag in extra_cols.items() if i < len(row)}
        out.append(make_recipient(cell(row, "phone"), cell(row, "name"), cell(row, "var1"),
                                  cell(row, "var2"), region, source=path.name,
                                  email=cell(row, "email"), cc=cell(row, "cc"),
                                  bcc=cell(row, "bcc"), attachment=cell(row, "attachment"),
                                  fields=extra))
    return out, warnings


def write_sample_csv(path) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["Phone", "Email", "Name", "Var1", "Var2", "Var3", "Attachment"])
        w.writerow(["+919876543210", "asha@example.com", "Asha", "Room 12", "Monday",
                    "10:30 AM", ""])
        w.writerow(["9876501234", "rahul@example.org", "Rahul", "Room 14", "Tuesday",
                    "2:00 PM", "rahul_letter.pdf"])


# ------------------------------------------------------------------ merge tags
def render_message(template: str, rec: Recipient, html_escape: bool = False) -> str:
    """Replace merge tags. With html_escape the inserted values are HTML-escaped
    (the template itself is the user's own HTML and is left alone)."""
    values = rec.tag_values()

    def sub(m: re.Match) -> str:
        key = m.group(1).lower()
        if key not in values:
            return m.group(0)
        val = values.get(key, "")
        if not val and m.group(2) is not None:
            val = m.group(2)
        return html.escape(val) if html_escape else val

    return TAG_RE.sub(sub, template or "")


def available_tags(recipients: list[Recipient]) -> set[str]:
    tags = set(BASE_TAGS)
    for r in recipients[:1000]:
        tags.update(r.fields.keys())
    return tags


def unknown_tags(template: str, known: set[str] | None = None) -> list[str]:
    known = known or BASE_TAGS
    return sorted({m.group(1) for m in TAG_RE.finditer(template or "")
                   if m.group(1).lower() not in known})


def csv_safe(value) -> str:
    """Stop spreadsheet formula injection when a report is opened in Excel."""
    s = "" if value is None else str(value)
    if re.fullmatch(r"[+-]?\d[\d ]*", s):        # plain numbers and phone numbers are safe
        return s
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s
