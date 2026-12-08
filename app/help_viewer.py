"""help_viewer.py - Searchable user guide window (assets/help/help.html)."""
from __future__ import annotations

import re

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QSplitter, QTextBrowser,
                               QTextEdit, QVBoxLayout)

from config import APP_NAME, resource_path
from infotips import attach_info_icons, tip

HELP_FILE = resource_path("assets/help/help.html")


class HelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} - Help")
        self.resize(1000, 740)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        lay = QVBoxLayout(self)

        bar = QHBoxLayout()
        self.back_btn = tip(QPushButton("Back"), "Go back to the previous place in the guide.")
        self.home_btn = tip(QPushButton("Contents"), "Jump to the table of contents.")
        self.find = tip(QLineEdit(), "Type a word and press Enter to find it. Every match "
                                     "is highlighted; Enter again goes to the next one.")
        self.find.setPlaceholderText("Search the help (e.g. app password, QR, attachment)")
        self.prev_btn = tip(QPushButton("Previous"), "Go to the previous match.")
        self.next_btn = tip(QPushButton("Next"), "Go to the next match.")
        self.count = QLabel("")
        self.browser_btn = tip(QPushButton("Open in browser"),
                               "Open this guide in your web browser, for printing.")
        for w in (self.back_btn, self.home_btn):
            bar.addWidget(w)
        bar.addWidget(self.find, 1)
        for w in (self.prev_btn, self.next_btn, self.count, self.browser_btn):
            bar.addWidget(w)
        lay.addLayout(bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.toc = QListWidget()
        self.toc.setMinimumWidth(220)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        self.view.setSearchPaths([str(HELP_FILE.parent)])
        if HELP_FILE.is_file():
            self.view.setSource(QUrl.fromLocalFile(str(HELP_FILE)))
        else:
            self.view.setHtml("<h2>Help file not found</h2><p>Please reinstall CommMate.</p>")
        split.addWidget(self.toc)
        split.addWidget(self.view)
        split.setSizes([240, 760])
        lay.addWidget(split, 1)
        self._build_toc()

        self.back_btn.clicked.connect(self.view.backward)
        self.home_btn.clicked.connect(lambda: self.show_section("top"))
        self.find.returnPressed.connect(self._search_or_next)
        self.find.textChanged.connect(lambda _t: self._highlight(move=False))
        self.next_btn.clicked.connect(lambda: self._step(False))
        self.prev_btn.clicked.connect(lambda: self._step(True))
        self.browser_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(HELP_FILE))))
        self.toc.itemClicked.connect(lambda it: self.show_section(it.data(Qt.ItemDataRole.UserRole)))
        attach_info_icons(self)

    def _build_toc(self) -> None:
        try:
            html = HELP_FILE.read_text(encoding="utf-8")
        except OSError:
            return
        for m in re.finditer(r'<a name="([^"]+)"></a>(?:<a id="[^"]+"></a>)?\s*<h2>(.*?)</h2>', html):
            title = re.sub(r"<[^>]+>", "", m.group(2))
            it = QListWidgetItem(title)
            it.setData(Qt.ItemDataRole.UserRole, m.group(1))
            self.toc.addItem(it)

    def show_section(self, anchor: str = "") -> None:
        self.view.scrollToAnchor(anchor or "top")

    # ------------------------------------------------------------- search
    def _highlight(self, move: bool = True) -> int:
        text = self.find.text().strip()
        sels = []
        if text:
            doc = self.view.document()
            fmt = QTextCharFormat()
            fmt.setBackground(QColor("#ffe58a"))
            fmt.setForeground(QColor("#111b21"))
            cur = QTextCursor(doc)
            while True:
                cur = doc.find(text, cur)
                if cur.isNull():
                    break
                sel = QTextEdit.ExtraSelection()
                sel.cursor = cur
                sel.format = fmt
                sels.append(sel)
                if len(sels) >= 2000:
                    break
        self.view.setExtraSelections(sels)
        self.count.setText(f"{len(sels)} found" if text else "")
        if move and sels:
            self._step(False)
        return len(sels)

    def _search_or_next(self) -> None:
        if not self.view.extraSelections():
            self._highlight(move=True)
        else:
            self._step(False)

    def _step(self, backward: bool) -> None:
        text = self.find.text().strip()
        if not text:
            return
        flags = QTextDocument.FindFlag.FindBackward if backward else QTextDocument.FindFlag(0)
        if not self.view.find(text, flags):
            cur = self.view.textCursor()
            cur.movePosition(QTextCursor.MoveOperation.End if backward
                             else QTextCursor.MoveOperation.Start)
            self.view.setTextCursor(cur)
            self.view.find(text, flags)

