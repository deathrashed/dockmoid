from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor, QPalette, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLabel,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .artwork import glyph, service_icon
from .theme import DARK_LINK, GAP, LIGHT_LINK, ROW, TIGHT


def _official(record):
    return record.get("Official") is True or record.get("Official") == "Official"


def _count(value):
    text = str(value).strip()
    return int(text) if text.isdecimal() and len(text) <= 20 else -1


def _compact(count):
    if count < 0:
        return "unavailable"
    for scale, suffix in ((10**9, "B"), (10**6, "M"), (1000, "k")):
        if count >= scale:
            digits = 0 if count >= 10 * scale else 1
            return f"{count / scale:.{digits}f}{suffix}"
    return str(count)


def _label(text):
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    return label


class _Elided(QLabel):
    def __init__(self, text, two_lines=False):
        super().__init__()
        self._full = " ".join(text.split())
        self._two_lines = two_lines
        self.setAccessibleName(self._full)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

    def sizeHint(self):
        size = super().sizeHint()
        size.setHeight(self.fontMetrics().height() * (2 if self._two_lines else 1))
        return size

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = self.width()
        metrics = self.fontMetrics()
        if not self._two_lines:
            self.setText(metrics.elidedText(self._full, Qt.TextElideMode.ElideMiddle, width))
            return
        if metrics.horizontalAdvance(self._full) <= width:
            self.setText(self._full)
            return
        layout = QTextLayout(self._full, self.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        line = layout.createLine()
        line.setLineWidth(width)
        layout.endLayout()
        split = line.textLength() * 2
        data = self._full.encode("utf-16-le")
        first = data[:split].decode("utf-16-le").rstrip()
        rest = data[split:].decode("utf-16-le").lstrip()
        self.setText(first + "\n" + metrics.elidedText(rest, Qt.TextElideMode.ElideRight, width))


class _Button(QPushButton):
    def __init__(self, text=""):
        super().__init__(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)


class _Result(_Button):
    selected = Signal(str)
    similarRequested = Signal(str)

    def _select(self):
        self.selected.emit(self._reference)

    def _search(self):
        self.similarRequested.emit(self._reference.rsplit("/", 1)[-1])

    def __init__(self, record, panel):
        super().__init__()
        name = record["Name"]
        reference = "docker.io/" + name
        self.setAccessibleName(f"Select {name}")
        self._reference = reference
        self.clicked.connect(self._select)
        self.selected.connect(panel.selected)
        self.similarRequested.connect(panel.similar)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(GAP, TIGHT, GAP, TIGHT)
        layout.setSpacing(TIGHT)
        header = QHBoxLayout()
        header.setSpacing(GAP)
        layout.addLayout(header)
        image = _label("")
        image.setPixmap(service_icon({"Image": name}).pixmap(20, 20))
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image.setFixedWidth(20)
        header.addWidget(image)
        self.title = _Elided(name)
        self.title.setObjectName("eyebrow")
        header.addWidget(self.title, 1)
        self.badge = _label("Official")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setContentsMargins(GAP, 0, GAP, 0)
        self.badge.setObjectName("value")
        self.badge.setVisible(_official(record))
        header.addStrut(20)
        header.addWidget(self.badge)
        description = record.get("Description")
        description = description.strip() if isinstance(description, str) else ""
        summary = _Elided(description or "No description", two_lines=True)
        if not description:
            summary.setObjectName("muted")
        layout.addWidget(summary)
        footer = QHBoxLayout()
        footer.setSpacing(GAP)
        stars = _compact(_count(record.get("Stars")))
        pulls = _compact(_count(record.get("Pulls")))
        self.stars = _label(f"★ {stars}")
        self.pulls = _label(f"↓ {pulls}")
        footer.addWidget(self.stars)
        self.stars.setObjectName("caption")
        self.pulls.setObjectName("caption")
        footer.addWidget(self.pulls)
        footer.addStretch()
        badge = "Official. " if not self.badge.isHidden() else ""
        self.setAccessibleDescription(f"{badge}{description}. Stars: {stars}. Pulls: {pulls}")
        layout.addLayout(footer)
        self.similar = _Button("Similar")
        self.similar.setAccessibleName(f"Similar to {name}")
        self.similar.clicked.connect(self._search)
        self.copy = _Button()
        self.copy.setAccessibleName(f"Copy reference for {name}")
        self.copy.setToolTip("Copy image reference")
        self.copy.clicked.connect(lambda: QApplication.clipboard().setText(reference))
        for action in (self.similar, self.copy):
            action.setProperty("nav", True)
            action.setMinimumHeight(ROW)
        footer.addWidget(self.similar)
        footer.addWidget(self.copy)
        self._colours()
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def sizeHint(self):
        return self.layout().sizeHint()

    def minimumSizeHint(self):
        return self.layout().minimumSize()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.similar.setText("Similar" if self.width() >= 360 else "")
        self.similar.setToolTip("Search for similar images")

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "copy"):
            self._colours()

    def _colours(self):
        dark = self.palette().window().color().lightness() < 128
        title = DARK_LINK if dark else LIGHT_LINK
        palette = self.title.palette()
        palette.setColor(QPalette.ColorRole.WindowText, QColor(title))
        self.title.setPalette(palette)
        color = self.palette().buttonText().color()
        self.similar.setIcon(glyph("search", color))
        self.copy.setIcon(glyph("copy", color))


class HubCards(QWidget):
    similar = Signal(str)
    selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(TIGHT)
        controls = QHBoxLayout()
        controls.setSpacing(GAP)
        self._official = QCheckBox("Official only")
        controls.addWidget(self._official)
        controls.addStretch()
        self._order = QComboBox()
        self._order.setAccessibleName("Sort images")
        self._order.addItems(["Most stars", "Most downloads", "Name"])
        controls.addWidget(self._order)
        layout.addLayout(controls)
        self._summary = _label("Search Docker Hub to find images")
        self._summary.setObjectName("muted")
        layout.addWidget(self._summary)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        content = QWidget()
        self._grid = QGridLayout(content)
        content.installEventFilter(self)
        self._scroll.setWidget(content)
        layout.addWidget(self._scroll, 1)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(GAP)
        self._columns = 0
        self._cards = []
        self._scroll.viewport().installEventFilter(self)
        self._records = []
        self._official.toggled.connect(self._refresh)
        self._order.currentIndexChanged.connect(self._refresh)

    def set_results(self, records):
        self._records = [dict(record, Name=record["Name"].strip()) for record in records
                         if isinstance(record, dict) and isinstance(record.get("Name"), str)
                         and record["Name"].strip()]
        self._refresh()

    def _refresh(self):
        while self._grid.count():
            card = self._grid.takeAt(0).widget()
            card.hide()
            card.deleteLater()
        results = [r for r in self._records if not self._official.isChecked() or _official(r)]
        key = ("Stars", "Pulls", "Name")[self._order.currentIndex()]
        if key == "Name":
            results.sort(key=lambda r: r["Name"].casefold())
        else:
            results.sort(key=lambda r: _count(r.get(key)), reverse=True)
        count = len(results)
        noun = "image" if count == 1 else "images"
        self._summary.setText(f"{count} {noun} · Select one to set it up" if count else "No matching images")
        self._cards = [_Result(record, self) for record in results]
        self._scroll.verticalScrollBar().setValue(0)
        self._columns = 0
        self._reflow()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.LayoutRequest and watched == self._scroll.widget():
            watched.setMinimumHeight(self._grid.sizeHint().height())
        elif event.type() == QEvent.Type.Resize and watched == self._scroll.viewport():
            self._reflow()
        return super().eventFilter(watched, event)

    def _reflow(self):
        minimum = max(320, 20 * self.fontMetrics().height())
        columns = max(1, (self._scroll.viewport().width() + GAP) // (minimum + GAP))
        if columns == self._columns:
            return
        self._columns = columns
        while self._grid.count():
            self._grid.takeAt(0)
        for column in range(max(columns, self._grid.columnCount())):
            self._grid.setColumnStretch(column, int(column < columns))
        for index, card in enumerate(self._cards):
            self._grid.addWidget(card, *divmod(index, columns))
        self._grid.activate()
