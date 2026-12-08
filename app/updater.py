"""
updater.py - Optional check for a newer CommMate release on GitHub.

Only api.github.com is contacted, over verified HTTPS, with a timeout and a
size cap. Nothing is downloaded or run automatically: the user is shown the
release page link (github.com only) and installs it themselves.
"""
from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request

from config import APP_VERSION, UPDATE_REPO

API_HOST = "api.github.com"
TIMEOUT = 10
MAX_BYTES = 512 * 1024


class UpdateError(Exception):
    pass


def parse_version(text: str) -> tuple[int, ...]:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def check(current: str = APP_VERSION, repo: str = UPDATE_REPO, opener=None) -> dict:
    """Return {'newer': bool, 'latest': str, 'url': str, 'notes': str}."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise UpdateError("Invalid update repository name.")
    url = f"https://{API_HOST}/repos/{repo}/releases/latest"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": "VU3INI-CommMate"})
    try:
        if opener is None:
            # fixed https URL to api.github.com built above, never user input
            resp = urllib.request.urlopen(req, timeout=TIMEOUT,  # nosec B310  # noqa: S310
                                          context=ssl.create_default_context())
        else:
            resp = opener(req)
        with resp:
            raw = resp.read(MAX_BYTES + 1)[:MAX_BYTES]
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError("No published release was found yet.") from exc
        raise UpdateError(f"Update server answered HTTP {exc.code}.") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise UpdateError("No internet connection, or GitHub could not be reached.") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise UpdateError("The update information could not be read.") from exc
    latest = str(data.get("tag_name") or data.get("name") or "")
    page = str(data.get("html_url") or "")
    parts = urllib.parse.urlsplit(page)
    if parts.scheme != "https" or parts.hostname != "github.com":
        page = f"https://github.com/{repo}/releases"
    return {"newer": parse_version(latest) > parse_version(current), "latest": latest,
            "url": page, "notes": str(data.get("body") or "")[:4000]}
