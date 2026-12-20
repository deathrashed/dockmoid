from functools import partial
from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from .artwork import glyph, service_icon
from .theme import GAP, PAGE, ROW, SECTION, TIGHT


_ICONS = {"image": "layers", "volume": "hard-drive", "network": "network"}


def _references(kind, name, identifier, container):
    if kind == "image":
        image = container.get("Image")
        if not isinstance(image, str) or not image:
            return False
        return image == name or bool(identifier and image.removeprefix("sha256:") == identifier.removeprefix("sha256:"))
    values = container.get("Networks" if kind == "network" else "Mounts")
    if isinstance(values, str):
        values = values.split(",")
    if not isinstance(values, (list, tuple)):
        return False
    targets = {name or identifier}
    if kind == "network":
        targets.add(identifier)
    targets.discard("")
    return any(isinstance(value, str) and value.strip() in targets for value in values)


class DetailButton(QPushButton):
    def __init__(self, text):
        super().__init__(text)
        self.setMinimumHeight(ROW)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)


class ContainerLink(DetailButton):
    def __init__(self, record):
        self._name = record.get("Names") or record["ID"]
        super().__init__(self._name.replace("&", "&&"))
        self.setObjectName("containerLink")
        self.setIcon(service_icon(record))
        self.setAccessibleName(f"Open container {self._name}")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setToolTip(f"<qt>{escape(self._name)}</qt>")
        self.setProperty("nav", True)
        self.setFlat(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = max(0, self.width() - self.iconSize().width() - 2 * PAGE)
        text = self.fontMetrics().elidedText(self._name, Qt.TextElideMode.ElideMiddle, width)
        self.setText(text.replace("&", "&&"))


class DetailLabel(QLabel):
    def set_value(self, text):
        self.setAccessibleName(text)
        self.setToolTip(f"<qt>{escape(text)}</qt>" if text else "")
        self.setText(self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_value(self.accessibleName())


class ResourceDetails(QWidget):
    open_container = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        summary = QFrame(objectName="toolbar")
        layout.addWidget(summary, 0, Qt.AlignmentFlag.AlignTop)
        body = QVBoxLayout(summary)
        body.setContentsMargins(GAP, GAP, GAP, GAP)
        body.setSpacing(TIGHT)
        header = QHBoxLayout()
        header.setSpacing(GAP)
        body.addLayout(header)
        self._icon = QLabel()
        header.addWidget(self._icon)
        self._title = DetailLabel(objectName="sectionTitle")
        header.addWidget(self._title, 1)
        self._copy = DetailButton("Copy reference")
        self._copy.setAccessibleName("Copy reference")
        self._copy.setToolTip("Copy reference")
        self._copy.clicked.connect(self._copy_reference)
        header.addWidget(self._copy)
        self._details = DetailLabel(objectName="muted")
        self._summary = QLabel(objectName="caption")
        self._summary.setWordWrap(True)
        for label in (self._details, self._summary):
            body.addWidget(label)
        for label in (self._title, self._details, self._summary):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._links = QScrollArea()
        self._links.setFrameShape(QFrame.Shape.NoFrame)
        self._links.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._links.setWidgetResizable(True)
        self._links.setAccessibleName("Related containers")
        layout.addWidget(self._links, 1)
        self.clear()

    def sizeHint(self):
        size = super().sizeHint()
        size.setWidth(max(340, size.width()))
        return size

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_copy()

    def _fit_copy(self):
        title_width = self._title.fontMetrics().horizontalAdvance(self._reference)
        copy_width = self._copy.fontMetrics().horizontalAdvance("Copy reference")
        compact = self.width() < title_width + copy_width + 96
        self._copy.setText("" if compact else "Copy reference")

    def _copy_reference(self):
        QApplication.clipboard().setText(self._reference)

    def clear(self):
        self._reference = ""
        self._copy.setEnabled(False)
        self._copy.hide()
        self._icon.hide()
        self._title.set_value("Select a resource")
        self._details.set_value("")
        self._details.hide()
        self._summary.clear()
        self._summary.hide()
        self._links.hide()
        previous = self._links.takeWidget()
        if previous is not None:
            previous.setEnabled(False)
            previous.deleteLater()

    def set_record(self, kind, record, containers):
        self.clear()
        kind = kind.lower().removesuffix("s")
        if not record or kind not in _ICONS:
            return
        name = record.get("Name") or ""
        identifier = record.get("ID") or ""
        if name in ("<none>", "<none>:<none>"):
            name = ""
        self._reference = name or identifier
        self._copy.setEnabled(bool(self._reference))
        self._copy.setIcon(glyph("copy", self.palette().buttonText().color()))
        self._icon.setPixmap(glyph(_ICONS[kind], self.palette().link().color()).pixmap(SECTION, SECTION))
        self._fit_copy()
        self._copy.setVisible(bool(self._reference))
        self._icon.show()
        self._title.set_value(self._reference)
        details = " · ".join(filter(None, (identifier if name else "", record.get("Details"))))
        self._details.set_value(details)
        self._details.setVisible(bool(details))
        self._summary.show()
        content = QWidget()
        rows = QVBoxLayout(content)
        rows.setContentsMargins(0, TIGHT, 0, 0)
        rows.setSpacing(0)
        seen = set()
        for container in containers:
            cid = container.get("ID")
            if not cid or cid in seen or not _references(kind, name, identifier, container):
                continue
            seen.add(cid)
            link = ContainerLink(container)
            link.clicked.connect(partial(self.open_container.emit, cid))
            rows.addWidget(link)
        self._summary.setText(f"Known references · {len(seen)}" if seen else "Usage unknown · No matching containers in inventory")
        rows.addStretch()
        self._links.setWidget(content)
        self._links.setVisible(bool(seen))
