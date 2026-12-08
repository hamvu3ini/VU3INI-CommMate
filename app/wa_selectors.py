"""
wa_selectors.py - CSS selectors used to drive WhatsApp Web.

WhatsApp changes its markup from time to time. Every role below has several
fallbacks, tried in order. If a future WhatsApp update breaks something, you
can fix it WITHOUT rebuilding the app: create
    %APPDATA%\\VU3INI-CommMate\\selectors.json
containing only the roles you want to override, e.g.
    {"compose_box": ["footer div[contenteditable='true']"]}
"""
from __future__ import annotations

import json
import logging

from config import SELECTORS_FILE

log = logging.getLogger(__name__)

DEFAULT_SELECTORS: dict[str, list[str]] = {
    # Present only once the account is linked and the chat list has loaded.
    "logged_in": [
        "#pane-side",
        "div[aria-label='Chat list']",
        "[data-testid='chat-list']",
        "span[data-icon='new-chat-outline']",
        "span[data-icon='chat']",
        "header [data-icon='menu']",
    ],
    # QR code shown on the "Link a device" landing page.
    "qr_ref": ["div[data-ref]"],
    "qr_canvas": [
        "div[data-ref] canvas",
        "canvas[aria-label*='Scan']",
        "canvas[aria-label*='scan']",
        "[data-testid='qrcode'] canvas",
    ],
    "qr_reload": [
        "div[data-ref] button",
        "button:has-text('Reload QR code')",
        "span[data-icon='refresh-large']",
        "span[data-icon='refresh-l-light']",
    ],
    # Message box at the bottom of an open chat.
    "compose_box": [
        "footer div[contenteditable='true'][data-tab]",
        "footer div[contenteditable='true']",
        "div[aria-placeholder='Type a message']",
        "div[aria-label='Type a message'][contenteditable='true']",
    ],
    "send_button": [
        "footer button[aria-label='Send']",
        "footer span[data-icon='send']",
        "footer span[data-icon='wds-ic-send-filled']",
        "button[aria-label='Send']",
    ],
    # Modal popups ("Starting chat", "Phone number shared via url is invalid").
    "popup": [
        "div[data-animate-modal-popup='true']",
        "div[role='dialog']",
    ],
    "popup_ok": [
        "div[data-animate-modal-popup='true'] button",
        "div[role='dialog'] button",
    ],
    # Attachment menu.
    "attach_button": [
        "footer button[title='Attach']",
        "footer button[aria-label='Attach']",
        "footer span[data-icon='plus-rounded']",
        "footer span[data-icon='plus']",
        "footer span[data-icon='clip']",
        "div[aria-label='Attach']",
    ],
    "media_input": [
        "input[type='file'][accept*='image']",
        "input[type='file'][accept*='video']",
    ],
    "document_input": [
        "input[type='file'][accept='*']",
        "input[type='file']:not([accept*='image'])",
    ],
    "attach_menu_media": [
        "li:has-text('Photos & videos')",
        "div[role='button']:has-text('Photos & videos')",
        "span:has-text('Photos & videos')",
    ],
    "attach_menu_document": [
        "li:has-text('Document')",
        "div[role='button']:has-text('Document')",
        "span:has-text('Document')",
    ],
    # Media/document preview screen after choosing a file.
    "caption_box": [
        "div[aria-placeholder='Add a caption']",
        "div[aria-label='Add a caption'][contenteditable='true']",
        "div[contenteditable='true'][data-lexical-editor='true']:not(footer *)",
    ],
    "media_send": [
        "div[aria-label='Send'][role='button']",
        "span[data-icon='wds-ic-send-filled']",
        "span[data-icon='send']",
        "button[aria-label='Send']",
    ],
    # Outgoing messages and their delivery ticks.
    "message_out": ["div.message-out", "div[class*='message-out']"],
    "msg_pending": ["span[data-icon='msg-time']", "span[data-icon='status-time']"],
    "msg_error": ["span[data-icon='msg-error']", "span[data-icon='error']"],
    # Logout.
    "menu_button": [
        "header span[data-icon='menu']",
        "header [aria-label='Menu']",
        "span[data-icon='more-refreshed']",
    ],
    "menu_logout": [
        "div[aria-label='Log out']",
        "li:has-text('Log out')",
        "div[role='button']:has-text('Log out')",
    ],
    "confirm_logout": [
        "div[role='dialog'] button:has-text('Log out')",
        "div[data-animate-modal-popup='true'] button:has-text('Log out')",
    ],
}

# Text fragments (lower-case) that mean "this number cannot be messaged".
INVALID_NUMBER_TEXTS = [
    "phone number shared via url is invalid",
    "isn't on whatsapp",
    "is not on whatsapp",
    "not on whatsapp",
    "invalid",
]

LOCALSTORAGE_ME_KEYS = ["last-wid-md", "last-wid"]


def load_selectors() -> dict[str, list[str]]:
    sel = {k: list(v) for k, v in DEFAULT_SELECTORS.items()}
    try:
        override = json.loads(SELECTORS_FILE.read_text(encoding="utf-8"))
        for key, value in override.items():
            if isinstance(value, str):
                value = [value]
            if isinstance(value, list) and value:
                sel[key] = [str(v) for v in value]
        log.info("Loaded selector overrides from %s", SELECTORS_FILE)
    except FileNotFoundError:
        pass
    except Exception as exc:  # malformed override file
        log.warning("Ignoring invalid %s: %s", SELECTORS_FILE, exc)
    return sel
