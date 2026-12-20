from html import escape

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QTextDocument, QTextOption
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from .models import state_colours
from .theme import GAP, PAGE, ROW, TIGHT


class _SelectableLabel(QLabel):
    def __init__(self, parent=None, **kwargs):
        super().__init__(parent, **kwargs)
        self.setTextFormat(Qt.TextFormat.PlainText)
        flags = Qt.TextInteractionFlag
        self.setTextInteractionFlags(flags.TextSelectableByMouse | flags.TextSelectableByKeyboard)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)


class _DataLabel(_SelectableLabel):
    def __init__(self, text="", **kwargs):
        super().__init__(**kwargs)
        self.setText(text)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def heightForWidth(self, width):
        document = QTextDocument()
        document.setDocumentMargin(0)
        document.setDefaultFont(self.font())
        document.setPlainText(self.text())
        document.setTextWidth(max(1, width))
        return int(document.size().height())

    def paintEvent(self, event):
        super().heightForWidth(self.width())
        document = self.findChild(QTextDocument)
        if document and document.defaultTextOption().wrapMode() == QTextOption.WrapMode.WordWrap:
            option = document.defaultTextOption()
            option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            document.setDefaultTextOption(option)
        super().paintEvent(event)
        if self.hasFocus():
            with QPainter(self) as painter:
                painter.setPen(self.palette().link().color())
                painter.drawRect(self.rect().adjusted(0, 0, -1, -1))


class Card(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setContentsMargins(TIGHT, TIGHT, TIGHT, TIGHT)


class Section(QFrame):
    def __init__(self, title, parent=None, *, expanded=True):
        super().__init__(parent)
        self.setObjectName("section")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.toggle = QToolButton(objectName="sectionHeader", text=title, checkable=True)
        self.toggle.setAccessibleName(title)
        self.toggle.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.toggle.setMinimumHeight(ROW)
        layout.addWidget(self.toggle)
        content = QWidget()
        self.body = QVBoxLayout(content)
        self.body.setContentsMargins(GAP, TIGHT, GAP, GAP)
        self.body.setSpacing(TIGHT)
        layout.addWidget(content)
        self.toggle.setChecked(expanded)
        self.toggle.toggled.connect(self._set_expanded)
        self._set_expanded(expanded)

    def _set_expanded(self, expanded):
        self.body.parentWidget().setVisible(expanded)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.toggle.setAccessibleDescription("Expanded" if expanded else "Collapsed")


class ActionButton(QPushButton):
    def __init__(self, text, parent=None, primary=False):
        super().__init__(text, parent)
        self.setProperty("primary", "true" if primary else "false")
        self.setAccessibleName(text)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(ROW)
        self.set_availability(True)

    def set_availability(self, enabled, reason=""):
        action = self.text()
        description = reason or (action if enabled else f"{action} is unavailable")
        if enabled and description == action and action in ("Start", "Stop", "Restart"):
            description = f"{action} the selected container"
        help_text = f"<qt>{escape(description)}</qt>" if "<" in description else description
        self.setToolTip(help_text)
        self.setWhatsThis(help_text)
        self.setStatusTip(description)
        self.setAccessibleDescription(description)
        self.setEnabled(enabled)


class Pill(_SelectableLabel):
    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setObjectName("pill")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.set_state(text)
        QApplication.instance().paletteChanged.connect(self._update_colours)

    def set_state(self, state):
        text = str(state or "").strip().title() or "Unknown"
        self.setText(text)
        self.setAccessibleName(f"Container state: {text}")
        self._update_colours()

    def _update_colours(self):
        foreground, background = state_colours(self.text())
        style = ("QLabel#pill { padding: 1px 7px; border: 1px solid transparent; "
                 "border-radius: 10px; font-weight: 600; "
                 f"background: {background}; color: {foreground}; }}"
                 f"QLabel#pill:focus {{ border-color: {foreground}; }}")
        if self.styleSheet() != style:
            self.setStyleSheet(style)


class _EmptyDetail(_DataLabel):
    def setText(self, text):
        super().setText(text)
        self.setHidden(not text)


class EmptyState(QFrame):
    def __init__(self, title, detail, parent=None):
        super().__init__(parent)
        self.setObjectName("emptyState")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(PAGE, PAGE, PAGE, PAGE)
        layout.setSpacing(TIGHT)
        layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.title = _DataLabel(title, objectName="sectionTitle")
        self.detail = _EmptyDetail(detail, parent=self, objectName="muted")
        for label in (self.title, self.detail):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(label)
