"""
infotips.py - The (i) information icons shown next to controls.

Usage while building a screen:
    tip(widget, "What this does and when to use it.")
Then, once the screen is built:
    attach_info_icons(root_widget)
Each tagged widget gets a small (i) beside it. Hovering the (i) shows the
help text (the widget itself shows the same text as its tooltip).
Menu actions use tip_action(), which shows the text when the item is hovered.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolTip, QWidget

INFO_PROP = "infoText"
_enabled = True


def set_enabled(on: bool) -> None:
    global _enabled
    _enabled = bool(on)


def tip(widget: QWidget, text: str) -> QWidget:
    widget.setToolTip(text)
    widget.setProperty(INFO_PROP, text)
    return widget


def tip_action(action: QAction, text: str) -> QAction:
    action.setToolTip(text)
    action.setStatusTip(text)
    return action


class InfoIcon(QLabel):
    """A small (i) that shows its help text immediately on hover."""

    def __init__(self, text: str, parent=None):
        super().__init__("ⓘ", parent)
        self.setObjectName("infoIcon")
        self.help_text = text
        self.setToolTip(text)
        self.setCursor(Qt.CursorShape.WhatsThisCursor)
        self.setAccessibleName("Information")
        self.setAccessibleDescription(text)
        self.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.setFixedWidth(16)

    def enterEvent(self, event):  # noqa: N802
        QToolTip.showText(self.mapToGlobal(QPoint(14, 14)), self.help_text, self)
        super().enterEvent(event)


def _wrap(widget: QWidget) -> bool:
    parent = widget.parentWidget()
    layout = parent.layout() if parent else None
    if layout is None:
        return False
    holder = QWidget(parent)
    holder.setObjectName("infoHolder")
    hl = QHBoxLayout(holder)
    hl.setContentsMargins(0, 0, 0, 0)
    hl.setSpacing(3)
    item = layout.replaceWidget(widget, holder, Qt.FindChildOption.FindDirectChildrenOnly)
    if item is None:
        # widget sits in a nested layout of the same parent: search recursively
        item = layout.replaceWidget(widget, holder)
        if item is None:
            holder.deleteLater()
            return False
    del item
    hl.addWidget(widget, 1)
    icon = InfoIcon(widget.property(INFO_PROP), holder)
    hl.addWidget(icon, 0)
    holder.setSizePolicy(widget.sizePolicy())
    was_hidden = widget.isHidden()
    widget.setHidden(False)
    holder.setHidden(was_hidden)          # the holder now carries the visibility
    widget.setProperty("infoAttached", True)
    return True


def set_shown(widget: QWidget, on: bool) -> None:
    """Show/hide a widget that may have been wrapped with an (i)."""
    holder = widget.parentWidget()
    if widget.property("infoAttached") and holder is not None and holder.objectName() == "infoHolder":
        holder.setVisible(on)
    else:
        widget.setVisible(on)


def attach_info_icons(root: QWidget) -> int:
    """Add an (i) beside every widget tagged with tip(). Returns how many."""
    if not _enabled:
        return 0
    count = 0
    for w in root.findChildren(QWidget):
        if w.property(INFO_PROP) and not w.property("infoAttached"):
            if _wrap(w):
                count += 1
    return count
