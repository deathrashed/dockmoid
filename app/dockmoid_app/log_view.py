import re
from collections import Counter

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QFontDatabase, QPainter, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QBoxLayout, QCheckBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QToolButton, QVBoxLayout, QWidget,
)

from .theme import PAGE, ROW, TIGHT


_CONTROL = re.compile(
    r"(?:\x1b[\]PX^_]|[\x90\x98\x9d-\x9f])[^\x07\x1b\x9c\r\n]*(?:\x07|\x1b\\|\x9c)?"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?|\x1b[ -/]*[0-~]"
    r"|[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f-\x9f]"
)
_TIMESTAMP = re.compile(
    r"^\d{4}-\d\d-\d\dT(\d\d:\d\d:\d\d)(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)(?=\s|$)", re.MULTILINE
)
_LEVEL = re.compile(
    r"\b(?:(?P<Err>error|fatal|exception|panic|crashed|critical)|(?P<Warn>warn(?:ing)?)"
    r"|(?P<Info>info|notice)|(?P<Debug>debug|trace))\b", re.IGNORECASE
)


class _Gutter(QWidget):
    def paintEvent(self, event):
        editor = self.parentWidget()
        block = editor.firstVisibleBlock()
        current = editor.textCursor().blockNumber()
        with QPainter(self) as painter:
            painter.setFont(editor.font())
            metrics = painter.fontMetrics()
            painter.fillRect(event.rect(), editor.palette().base())
            while block.isValid():
                start = editor.cursorRect(QTextCursor(block))
                if start.top() > event.rect().bottom():
                    break
                if start.bottom() >= event.rect().top():
                    number = block.blockNumber()
                    ink = editor.palette().text() if number == current else editor.palette().placeholderText()
                    painter.setPen(ink.color())
                    label = str(number + 1)
                    x = self.width() - TIGHT - metrics.horizontalAdvance(label)
                    baseline = start.top() + block.layout().lineAt(0).ascent()
                    painter.drawText(QPointF(x, baseline), label)
                block = block.next()


class _Editor(QPlainTextEdit):
    def __init__(self):
        super().__init__(objectName="viewer", accessibleName="Logs", readOnly=True)
        self.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.setLineWrapMode(self.LineWrapMode.NoWrap)
        self.gutter = _Gutter(self, accessibleName="Line numbers")
        self.blockCountChanged.connect(self._layout_gutter)
        self.updateRequest.connect(lambda rect, dy: self.gutter.update())
        self.cursorPositionChanged.connect(self.gutter.update)
        self._layout_gutter()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_gutter()

    def event(self, event):
        handled = super().event(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.DevicePixelRatioChange) and hasattr(self, "gutter"):
            self._layout_gutter()
            self.gutter.update()
        return handled

    def _layout_gutter(self):
        width = self.fontMetrics().horizontalAdvance("9" * len(str(self.blockCount()))) + 2 * TIGHT
        if width != self.viewportMargins().left():
            self.setViewportMargins(width, 0, 0, 0)
        rect = self.viewport().geometry()
        self.gutter.setGeometry(rect.x() - width, rect.y(), width, rect.height())


class LogView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.editor = _Editor()
        self.setFocusProxy(self.editor)
        self.search = QLineEdit(placeholderText="Find in logs", accessibleName="Find in logs")
        self.search.setToolTip("Find in logs (Ctrl+F). Enter for next, Shift+Enter for previous.")
        self.search.textChanged.connect(self._search_changed)
        self.wrap = QCheckBox("Wrap", accessibleName="Wrap lines")
        self.wrap.setMinimumHeight(ROW)
        self.wrap.toggled.connect(self._wrap)
        self.full = QCheckBox("Full time", accessibleName="Full timestamps")
        self.full.setToolTip("Show original timestamps with date, fractional seconds and time zone")
        self.full.setMinimumHeight(ROW)
        self.full.toggled.connect(self._render)
        self.counts = QLabel(objectName="caption", wordWrap=True)
        self.counts.setTextFormat(Qt.TextFormat.PlainText)

        find = QHBoxLayout()
        find.setSpacing(TIGHT)
        find.addWidget(self.search, 1)
        self.matches = self._arrows(find, "match", self._find)
        actions = QHBoxLayout()
        actions.setSpacing(TIGHT)
        actions.addWidget(self.wrap)
        actions.addWidget(self.full)
        actions.addStretch()
        actions.addWidget(QLabel("Err", accessibleName="Error navigation"))
        self.jumps = self._arrows(actions, "error", self._jump)
        self.bar = QVBoxLayout()
        self.bar.setSpacing(TIGHT)
        self.bar.addLayout(find, 1)
        self.bar.addLayout(actions)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(TIGHT)
        layout.addLayout(self.bar)
        layout.addWidget(self.editor, 1)
        layout.addWidget(self.counts)
        self.setMinimumWidth(actions.minimumSize().width())
        for widget in (self.search, self.editor, self.wrap, self.full, *self.matches, *self.jumps):
            widget.installEventFilter(self)
        self.setTabOrder(self.search, self.matches[0])
        self.setTabOrder(self.jumps[-1], self.editor)
        self.clear()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        direction = QBoxLayout.Direction
        minimum = self.bar.itemAt(1).minimumSize().width() + self.bar.itemAt(0).sizeHint().width()
        self.bar.setDirection(direction.LeftToRight if self.width() >= minimum + PAGE else direction.TopToBottom)

    @staticmethod
    def _arrows(layout, target, callback):
        buttons = []
        for name, arrow in (("Previous", Qt.ArrowType.UpArrow), ("Next", Qt.ArrowType.DownArrow)):
            title = f"{name} {target}"
            button = QToolButton(accessibleName=title, toolTip=title, arrowType=arrow)
            button.setMinimumSize(ROW, ROW)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.clicked.connect(lambda checked=False, back=name == "Previous": callback(back))
            layout.addWidget(button)
            buttons.append(button)
        return buttons

    def eventFilter(self, widget, event):
        if event.type() not in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            return False
        key = event.key()
        focus = key == Qt.Key.Key_F and event.modifiers() == Qt.KeyboardModifier.ControlModifier
        escape = widget is self.search and key == Qt.Key.Key_Escape
        enter = widget is self.search and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if not (focus or escape or enter or key == Qt.Key.Key_F3):
            return False
        event.accept()
        if event.type() == QEvent.Type.KeyPress:
            if focus:
                self.search.setFocus()
                self.search.selectAll()
            elif escape:
                self.search.clear()
                self.editor.setFocus()
            else:
                self._find(bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
        return True

    def clear(self):
        self.set_logs("")

    def set_logs(self, text: str):
        clean = _CONTROL.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
        self._text = clean.replace("\u2029", "\n")
        self._errors = []
        counts = Counter()
        for index, line in enumerate(self._text.split("\n")):
            match = _LEVEL.search(line, 0, 200)
            if match:
                counts[match.lastgroup] += 1
                if match.lastgroup == "Err":
                    self._errors.append(index)
        self._summary = " · ".join(f"{level} {counts[level]}" for level in _LEVEL.groupindex)
        for button in self.jumps:
            button.setEnabled(bool(self._errors))
        self.search.clear()
        self._render(reset=True)

    def _render(self, *, reset=False):
        line = 0 if reset else self.editor.textCursor().blockNumber()
        first = 0 if reset else self.editor.firstVisibleBlock().blockNumber()
        self.editor.setPlainText(self._text if self.full.isChecked() else _TIMESTAMP.sub(r"\1", self._text))
        doc = self.editor.document()
        self.editor.setTextCursor(QTextCursor(doc.findBlockByNumber(line)))
        self.editor.verticalScrollBar().setValue(doc.findBlockByNumber(first).firstLineNumber())
        self._search_changed()

    def _wrap(self, enabled):
        mode = QPlainTextEdit.LineWrapMode
        self.editor.setLineWrapMode(mode.WidgetWidth if enabled else mode.NoWrap)

    def _search_changed(self):
        self.counts.setText(self._summary)
        for button in self.matches:
            button.setEnabled(bool(self.search.text() and self._text))

    def _find(self, back):
        query = self.search.text()
        if not query:
            return
        flags = QTextDocument.FindFlag.FindBackward if back else QTextDocument.FindFlag(0)
        doc = self.editor.document()
        cursor = doc.find(query, self.editor.textCursor(), flags)
        if cursor.isNull():
            cursor = doc.find(query, doc.characterCount() - 1 if back else 0, flags)
        if cursor.isNull():
            cursor = self.editor.textCursor()
            cursor.clearSelection()
            self.counts.setText("No matches")
        else:
            self.counts.setText(self._summary)
        self.editor.setTextCursor(cursor)

    def _jump(self, back):
        here = self.editor.textCursor().blockNumber()
        if back:
            index = next((i for i in reversed(self._errors) if i < here), self._errors[-1])
        else:
            index = next((i for i in self._errors if i > here), self._errors[0])
        cursor = QTextCursor(self.editor.document().findBlockByNumber(index))
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        self.editor.setTextCursor(cursor)
        self.editor.centerCursor()
