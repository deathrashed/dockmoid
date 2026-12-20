import json
import os
import re
import time
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QSettings, QSize, Qt, QThreadPool, QTimer, QPoint, Signal
from PySide6.QtGui import QActionGroup, QColor, QContextMenuEvent, QCursor, QFontDatabase, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QFrame, QGridLayout, QToolButton, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QScrollArea, QSizePolicy, QSpinBox, QSplitter, QStyle, QStyledItemDelegate, QToolTip, QStackedWidget, QSystemTrayIcon, QTabBar, QTabWidget, QTableView,
    QVBoxLayout, QWidget,
)

from .artwork import brand_icon, glyph, service_icon
from .inventory import InventoryView, _status
from .overview import Overview
from .log_view import LogView
from .theme import PAGE, GAP, TIGHT, ROW, SECTION
from .compose import SERVICE_NAME, compose_config_command, compose_update_command, compose_up_command
from .diagnostics import diagnose, redact_report
from .desktop import DESKTOP_ID, desktop_entry
from .engine import Engine, action_command, available_actions, list_command, parse_containers, parse_records, resource_commands, resource_list_command, validate_connection
from .hub import SearchTask
from .hub_cards import HubCards
from .resource_details import ResourceDetails, _references
from .doctor_findings import DoctorFindings
from .components import ActionButton, Section, EmptyState, Pill
from .migration import VIEW_MODES, read_widget_settings
from .models import ContainerModel, RecordModel
from .runner import CommandRunner
from .service_icons import PreparedIcon, ServiceIcons
from . import menu_ui, theme


VALIDATING = "Validating service…"
STARTING = "Starting the selected service…"
PAGES = ("Containers", "Deploy", "Resources", "Doctor", "Activity")
RESOURCE_KINDS = {"Images": "image", "Volumes": "volume", "Networks": "network"}
DETAIL_LEVELS = ("Compact", "Standard", "Detailed", "Expanded")


def connection_label(engine):
    value = (engine.connection or engine.context).strip()
    if not value:
        return "Default"
    if re.fullmatch(r"[A-Za-z0-9_.-]+", value):
        return value
    try:
        uri = urlsplit(value)
        host = uri.hostname
        port = uri.port
    except ValueError:
        return "Invalid connection"
    if uri.scheme in {"unix", "npipe"}:
        return "Local socket"
    if not host or not re.fullmatch(r"[A-Za-z0-9_.:-]+", host):
        return "Custom connection"
    if ":" in host:
        host = f"[{host}]"
    return f"{host}:{port}" if port is not None else host


def inventory_state(record):
    status = str(record.get("Status", "")).casefold()
    health = re.search(r"\b(unhealthy|healthy|starting)\b", status)
    return record.get("State", "unknown"), record.get("Health") or (health.group() if health else "")


def image_reference(name):
    name = name.removeprefix("docker.io/").removeprefix("library/")
    return name if ":" in name.rsplit("/", 1)[-1] or "@" in name else f"{name}:latest"


def problem(record):
    return _status(record) in {"Unhealthy", "Failed", "Restarting", "Paused"}


class OrderedContainers(ContainerModel):
    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and section == 2 and role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignCenter
        return super().headerData(section, orientation, role)

    def _rebuild(self):
        self._rows = [("container", record) for record in self._containers]


SYMBOLS = {
    "Doctor": "stethoscope", "Activity": "bell-ring", "Settings": "sliders-horizontal",
    "Refresh": "refresh-cw", "Quit": "log-out", "Export": "download",
    "Browse": "folder-open", "Remove": "trash",
}


def icon(name):
    return glyph(SYMBOLS[name], QApplication.palette().windowText().color())


def separator(height):
    line = QFrame()
    line.setFixedSize(1, height)
    line.setFrameShape(QFrame.Shape.VLine)
    return line


def label(text, role="muted"):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(role)
    widget.setWordWrap(role in {"muted", "status", "banner"})
    return widget


def show_error(widget, message):
    widget.setToolTip(escape(message))
    widget.setAccessibleDescription(message)
    summary = " ".join(message.split())
    widget.setText(widget.fontMetrics().elidedText(summary, Qt.TextElideMode.ElideRight, 580))


def panel_layout(title=""):
    panel = QWidget()
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(PAGE, GAP, PAGE, PAGE)
    layout.setSpacing(GAP)
    if title:
        layout.addWidget(label(title, "sectionTitle"))
    return panel, layout


def strip(parent, role="toolbar"):
    frame = QFrame(objectName=role)
    bar = QHBoxLayout(frame)
    bar.setContentsMargins(PAGE, TIGHT, PAGE, TIGHT)
    bar.setSpacing(GAP)
    parent.addWidget(frame)
    return bar


def page_layout(title, *actions):
    page, layout = panel_layout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    header = strip(layout)
    header.addWidget(label(title, "pageTitle"))
    header.addSpacing(GAP)
    for action in actions:
        header.addWidget(action, int(isinstance(action, (QLabel, QLineEdit))))
    if not any(isinstance(action, (QLabel, QLineEdit)) for action in actions):
        header.addStretch()
    return page, layout


def form_layout():
    form = QFormLayout()
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setSpacing(GAP)
    return form


def output_view(name):
    view = QPlainTextEdit(objectName="viewer")
    view.setAccessibleName(name)
    view.setReadOnly(True)
    view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
    view.document().setDocumentMargin(TIGHT)
    return view


def confirm(parent, title, detail):
    buttons = QMessageBox.StandardButton
    return QMessageBox.question(parent, title, escape(detail).replace("\n", "<br>"),
                                buttons.Yes | buttons.No, buttons.No)


class PortMappingDelegate(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        width = option.rect.width() - 20
        measure = option.fontMetrics.horizontalAdvance
        if not option.rect.isValid() or measure(option.text) <= width:
            return
        mappings = [part.strip() for part in option.text.split(",") if part.strip()]
        tcp_only = all(part.endswith("/tcp") for part in mappings)
        summary = f"+{len(mappings)}"
        prefix = ""
        for shown, part in enumerate(mappings, 1):
            if "->" in part:
                part = part.rsplit(":", 1)[-1].replace("->", "→")
            if tcp_only:
                part = part.removesuffix("/tcp")
            prefix = f"{prefix}, {part}" if prefix else part
            hidden = len(mappings) - shown
            candidate = f"{prefix} +{hidden}" if hidden else prefix
            if measure(candidate) <= width:
                summary = candidate
            elif measure(prefix) > width:
                break
        option.text = summary


class InventoryTable(QTableView):
    def __init__(self, name, model, weights):
        super().__init__()
        self.weights = weights
        self.setAccessibleName(name)
        self.setModel(model)
        self.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(max(ROW, self.fontMetrics().height() + GAP))
        self.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.horizontalHeader().setMinimumSectionSize(24)
        model.modelReset.connect(self.fit_columns)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_columns()

    def fit_columns(self):
        width = self.viewport().width()
        if width <= 0:
            return
        weights = self.weights
        if isinstance(self.model(), ContainerModel) and width < 760:
            weights = (22, 20, 17, 20, 21)
        sizes = [width * weight // sum(weights) for weight in weights]
        if isinstance(self.model(), ContainerModel):
            status_budget = self.fontMetrics().horizontalAdvance("Unhealthy…") + 20
            sizes[3] = max(sizes[3], min(status_budget, width // 4))
        sizes[0] += width - sum(sizes)
        for column, size in enumerate(sizes):
            self.setColumnWidth(column, size)

    def viewportEvent(self, event):
        if event.type() == event.Type.ToolTip:
            index = self.indexAt(event.pos())
            if index.isValid():
                text = str(index.data(Qt.ItemDataRole.ToolTipRole) or index.data() or "")
                QToolTip.showText(event.globalPos(), escape(text).replace("\n", "<br>"), self)
                return True
        return super().viewportEvent(event)


class ContainerTable(InventoryTable):
    context_requested = Signal(str, QPoint)

    def contextMenuEvent(self, event):
        event.accept()
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            self._keyboard_context()
        else:
            self._request_context(self.indexAt(event.pos()), event.globalPos())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Menu or (
            event.key() == Qt.Key.Key_F10 and event.modifiers() == Qt.KeyboardModifier.ShiftModifier
        ):
            event.accept()
            if not event.isAutoRepeat():
                self._keyboard_context()
            return
        super().keyPressEvent(event)

    def _keyboard_context(self):
        index = self.currentIndex()
        if index.isValid() and self.selectionModel().isSelected(index):
            self.scrollTo(index)
            self._request_context(index, self.viewport().mapToGlobal(self.visualRect(index).center()))

    def _request_context(self, index, point):
        record = self.model().record_at(index.row())
        if record:
            self.context_requested.emit(record["ID"], point)


class InspectorTitle(QLabel):
    def __init__(self):
        super().__init__()
        self.setObjectName("sectionTitle")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def sizeHint(self):
        size = super().sizeHint()
        size.setWidth(self.fontMetrics().horizontalAdvance(self.accessibleName()) + 2)
        return size

    def set_name(self, name):
        if self.accessibleName() != name:
            self.updateGeometry()
        self.setToolTip(name)
        self.setAccessibleName(name)
        self.setText(self.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_name(self.accessibleName())


def truth(value):
    return value is True or str(value).casefold() in {"1", "true", "yes", "on"}


NUMERIC_SETTINGS = {
    "poll_seconds": (1, 600, 5),
    "alert_cpu": (0, 100, 90),
    "alert_memory": (0, 100, 90),
    "alert_seconds": (0, 3600, 120),
}


def bounded_setting(settings, key):
    lower, upper, default = NUMERIC_SETTINGS[key]
    try:
        value = int(str(settings.value(key, default)))
    except ValueError:
        return default
    return value if lower <= value <= upper else default


def detail_level(settings):
    level = str(settings.value("detail_level", 1))
    return int(level) if level in ("0", "1", "2", "3") else 1


class CheckLabel(QLabel):
    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.buddy().setFocus(Qt.FocusReason.MouseFocusReason)
            self.buddy().click()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class SettingsDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Dockmoid settings")
        self.settings = settings
        layout = QVBoxLayout(self)
        layout.setContentsMargins(PAGE, GAP, PAGE, PAGE)
        layout.setSpacing(GAP)
        layout.addWidget(label("Settings", "pageTitle"))
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        body = QWidget()
        groups = QVBoxLayout(body)
        groups.setContentsMargins(0, 0, TIGHT, 0)
        groups.setSpacing(0)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)

        def category(name):
            section = Section(name)
            groups.addWidget(section)
            section.body.setContentsMargins(GAP, TIGHT, GAP, TIGHT)
            grid = QGridLayout()
            grid.setHorizontalSpacing(PAGE)
            grid.setVerticalSpacing(TIGHT)
            grid.setColumnStretch(0, 1)
            section.body.addLayout(grid)
            return grid

        def row(grid, title, field):
            caption = CheckLabel(title) if isinstance(field, QCheckBox) else QLabel(title)
            caption.setWordWrap(isinstance(field, QCheckBox))
            caption.setBuddy(field)
            field.setAccessibleName(title.replace("&", ""))
            index = grid.rowCount() if grid.count() else 0
            grid.addWidget(caption, index, 0)
            grid.addWidget(field, index, 1, Qt.AlignmentFlag.AlignRight)

        def choice(key, values):
            field = QComboBox()
            for value in values:
                field.addItem(value.title(), value)
            field.setCurrentIndex(max(0, field.findData(settings.value(key))))
            return field

        def check(grid, title, key, default=False):
            field = QCheckBox()
            field.setFixedWidth(ROW)
            field.setChecked(truth(settings.value(key, default)))
            row(grid, title, field)
            return field

        def number(grid, title, key, suffix):
            lower, upper, _ = NUMERIC_SETTINGS[key]
            field = QSpinBox()
            field.setRange(lower, upper)
            field.setSuffix(suffix)
            field.setValue(bounded_setting(settings, key))
            row(grid, title, field)
            return field

        fields = category("Engine and access")
        self.engine = choice("engine", ("docker", "podman"))
        row(fields, "&Engine", self.engine)
        self.connection = QLineEdit()
        try:
            self.connection.setText(validate_connection(str(settings.value("connection", ""))))
        except ValueError:
            self.connection.setPlaceholderText("Replace invalid connection before saving")
        else:
            self.connection.setPlaceholderText("Context, connection name or URI")
        connection_label = QLabel("&Connection")
        connection_label.setBuddy(self.connection)
        self.connection.setAccessibleName("Connection")
        hint = "Leave blank for the engine default."
        self.connection.setAccessibleDescription(hint)
        fields.addWidget(connection_label, 1, 0)
        fields.setColumnStretch(1, 1)
        fields.addWidget(self.connection, 1, 1)
        hint_label = label(hint, "caption")
        hint_label.setWordWrap(True)
        fields.addWidget(hint_label, 2, 1)
        fields.setRowMinimumHeight(3, TIGHT)
        self.poll = number(fields, "&Refresh interval", "poll_seconds", " s")
        self.read_only = check(fields, "Read-&only mode", "read_only")
        self.read_only.setAccessibleDescription("Prevent changes to the engine.")
        self.read_only.setToolTip(self.read_only.accessibleDescription())

        display = category("Display")
        self.theme_mode = choice("theme", ("system", "light", "dark"))
        self.view = choice("view_mode", VIEW_MODES.values())
        self.detail = QComboBox()
        self.detail.addItems(DETAIL_LEVELS)
        self.detail.setCurrentIndex(detail_level(settings))
        row(display, "&Appearance", self.theme_mode)
        row(display, "Container &view", self.view)
        row(display, "&Detail level", self.detail)

        options = category("Startup and background")
        self.keep = check(options, "&Keep running in the background", "keep_running")
        self.autostart = check(options, "Start automatically at &login", "autostart")
        self.minimized = check(options, "Start mi&nimized to the tray", "start_minimized")

        alerts = category("Alerts")
        self.alerts = check(alerts, "Crash, &health and resource alerts", "alerts_enabled", True)
        self.cpu = number(alerts, "C&PU threshold", "alert_cpu", " %")
        self.memory = number(alerts, "&Memory threshold", "alert_memory", " %")
        self.hold = number(alerts, "Threshold dura&tion", "alert_seconds", " s")
        note = label("Set a threshold to 0% to turn off that resource alert.", "caption")
        note.setWordWrap(True)
        alerts.addWidget(note, 4, 0, 1, 2)
        self.import_button = QPushButton("Import Plasma widget settings…")
        self.import_button.clicked.connect(self.import_widget_settings)
        groups.addSpacing(TIGHT)
        groups.addWidget(self.import_button, 0, Qt.AlignmentFlag.AlignLeft)
        groups.addStretch()
        self.imported = {}
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setProperty("primary", "true")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.ensurePolished()
        for controls, minimum in (((self.engine, self.theme_mode, self.view, self.detail), 5 * ROW),
                                  ((self.poll, self.cpu, self.memory, self.hold), 3 * ROW)):
            width = max(minimum, max(field.sizeHint().width() for field in controls) + GAP)
            for field in controls:
                field.setFixedWidth(width)
        area = self.screen().availableGeometry()
        width = min(max(18 * ROW, self.fontMetrics().averageCharWidth() * 72), area.width() - 2 * GAP)
        height = groups.heightForWidth(width - 2 * PAGE) + layout.sizeHint().height() - scroll.sizeHint().height()
        self.resize(width, min(height, area.height() - 2 * ROW))

    def import_widget_settings(self):
        path, _filter = QFileDialog.getOpenFileName(self, "Choose Plasma applet settings", str(Path.home() / ".config"))
        if not path:
            return
        try:
            imported = read_widget_settings(path)
        except (OSError, RuntimeError, ValueError) as error:
            QMessageBox.warning(self, "Import failed", str(error))
            return
        if not imported:
            QMessageBox.information(self, "No supported settings", "No compatible Dockmoid settings were found in that file.")
            return
        active = {"engine", "connection", "poll_seconds", "view_mode", "detail_level", "read_only",
                  "custom_icons", "custom_icon_files", "icon_directory"}
        preview = "\n".join(f"{key}: {value}" for key, value in imported.items() if key in active)
        stored = [f"{key}: {value}" for key, value in imported.items() if key not in active]
        if stored:
            preview += "\n\nStored only. These settings have no effect in the desktop app.\n" + "\n".join(stored)
        if confirm(self, "Import these settings?", preview) != QMessageBox.StandardButton.Yes:
            return
        self.imported = imported
        for key, field in (("engine", self.engine), ("view_mode", self.view)):
            index = field.findData(imported.get(key))
            if index >= 0:
                field.setCurrentIndex(index)
        self.connection.setText(imported.get("connection", self.connection.text()))
        self.poll.setValue(imported.get("poll_seconds", self.poll.value()))
        self.detail.setCurrentIndex(imported.get("detail_level", self.detail.currentIndex()))
        self.read_only.setChecked(imported.get("read_only", self.read_only.isChecked()))

    def values(self):
        return {
            **self.imported,
            "read_only": self.read_only.isChecked(), "detail_level": self.detail.currentIndex(),
            "engine": self.engine.currentData(), "connection": self.connection.text().strip(),
            "poll_seconds": self.poll.value(), "view_mode": self.view.currentData(),
            "theme": self.theme_mode.currentData(), "keep_running": self.keep.isChecked(),
            "autostart": self.autostart.isChecked(), "start_minimized": self.minimized.isChecked(),
            "alerts_enabled": self.alerts.isChecked(), "alert_cpu": self.cpu.value(),
            "alert_memory": self.memory.value(), "alert_seconds": self.hold.value(),
        }


class PopupRow(QStyledItemDelegate):
    def paint(self, painter, option, index):
        state = index.data(Qt.ItemDataRole.UserRole + 1)
        if not state:
            return super().paint(painter, option, index)
        self.initStyleOption(option, index)
        style = option.widget.style()
        text = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, option.widget)
        width = text.width() - option.fontMetrics.horizontalAdvance(state) - 20
        option.text = option.fontMetrics.elidedText(option.text, Qt.TextElideMode.ElideRight, max(0, width))
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)
        selected = option.state & QStyle.StateFlag.State_Selected
        painter.save()
        painter.setPen(option.palette.highlightedText().color() if selected else option.palette.text().color())
        painter.drawText(text.adjusted(0, 0, -4, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, state)
        painter.restore()


class PopupList(QListWidget):
    def sizeHint(self):
        size = super().sizeHint()
        size.setHeight((self.sizeHintForRow(0) + 2 * self.spacing()) * self.count() + 8)
        return size


class QuickPopup(QFrame):
    def __init__(self, owner):
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.owner = owner
        self.available_area = self.screen().availableGeometry()
        self.setObjectName("card")
        self.setMinimumWidth(340)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(8)
        brand = QHBoxLayout()
        self.mark = QLabel()
        self.setWindowIcon(owner.windowIcon())
        self.mark.setPixmap(self.windowIcon().pixmap(32, 32))
        brand.addWidget(self.mark)
        brand.addWidget(label("Dockmoid", "brand"), 1)
        layout.addLayout(brand)
        self.summary = label("", "status")
        layout.addWidget(self.summary)
        self.list = PopupList()
        self.list.setItemDelegate(PopupRow(self.list))
        self.list.setIconSize(QSize(24, 24))
        self.list.setMinimumHeight(1)
        self.list.setAccessibleName("Container status")
        self.list.setAlternatingRowColors(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setSpacing(2)
        self.list.itemActivated.connect(self.open_item)
        self.list.itemClicked.connect(self.open_item)
        layout.addWidget(self.list, 1)
        bar = QHBoxLayout()
        open_button = ActionButton("Open manager", primary=True)
        open_button.clicked.connect(self.open_main)
        refresh_button = QPushButton("Refresh")
        refresh_button.setMinimumHeight(open_button.minimumHeight())
        owner.symbols[refresh_button] = "refresh-cw"
        refresh_button.clicked.connect(owner.refresh_containers)
        bar.addWidget(open_button)
        bar.addWidget(refresh_button)
        layout.addLayout(bar)
        self.artwork = []
        self.refresh_rows()

    def refresh_icons(self, color):
        for entry, artwork in self.artwork:
            entry.setIcon(self._row_icon(artwork, color))

    @staticmethod
    def _row_icon(artwork, color):
        if artwork.cacheKey() == brand_icon().cacheKey():
            return glyph("container", color)
        if color.lightness() < 128:
            return artwork
        sample = artwork.pixmap(16, 16).toImage()
        pixels = [sample.pixelColor(x, y) for x in range(sample.width()) for y in range(sample.height())]
        ink = [c.lightness() for c in pixels if c.alpha() > 180]
        if not ink or sum(ink) / len(ink) >= 75:
            return artwork
        tile = QPixmap(48, 48)
        tile.fill(Qt.GlobalColor.transparent)
        with QPainter(tile) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(tile.rect(), 9, 9)
            artwork.paint(painter, 6, 6, 36, 36)
        return QIcon(tile)

    def refresh_rows(self):
        self.artwork.clear()
        self.list.clear()
        rows = self.owner.containers
        status = self.owner.engine_status.text()
        if self.owner.simulate is None:
            status = f"{self.owner.engine().name.title()} · {status}"
        if rows:
            running = sum(item.get("State") == "running" for item in rows)
            status += f"  ·  {running} of {len(rows)} running"
            if not self.owner.banner.isHidden():
                status += " (last known)"
        self.summary.setText(status)
        self.owner.tray.setToolTip(f"Dockmoid · {status}")
        for item in sorted(rows, key=lambda r: not problem(r))[:12]:
            name = item.get("Names") or item.get("ID", "")
            state = _status(item)
            entry = QListWidgetItem(name)
            self.list.addItem(entry)
            entry.setData(Qt.ItemDataRole.UserRole + 1, state)
            entry.setData(Qt.ItemDataRole.AccessibleTextRole, f"{name}, {state}")
            entry.setToolTip(escape(name))
            artwork = service_icon(item)
            self.artwork.append((entry, artwork))
            entry.setIcon(self._row_icon(artwork, QApplication.palette().windowText().color()))
            entry.setData(Qt.ItemDataRole.UserRole, item["ID"])
        if not rows:
            message = "No containers found" if self.owner.inventory_loaded else "Waiting for inventory…"
            self.list.addItem(QListWidgetItem(message))
        self.list.updateGeometry()
        if self.isVisible():
            self.fit_screen()

    def fit_screen(self, point=None):
        area = self.available_area
        self.setMinimumWidth(min(340, area.width()))
        self.setMaximumWidth(area.width())
        self.setMaximumHeight(max(1, area.height() - 8))
        self.adjustSize()
        position = self.pos() if point is None else point - QPoint(self.width(), self.height())
        self.move(max(area.left(), min(position.x(), area.right() - self.width() + 1)),
                  max(area.top(), min(position.y(), area.bottom() - self.height() + 1)))

    def open_item(self, item):
        identifier = item.data(Qt.ItemDataRole.UserRole)
        self.open_main()
        if identifier:
            self.owner.open_container(identifier)

    def open_main(self):
        self.hide()
        self.owner.show_window()


class MainWindow(QMainWindow):
    def __init__(self, simulate=None, theme_override=None):
        super().__init__()
        self.setWindowTitle("Dockmoid")
        self.setWindowIcon(brand_icon())
        area = self.screen().availableGeometry()
        self.resize(min(1180, area.width() - 2 * GAP), min(760, area.height() - 2 * ROW))
        self.settings = QSettings("Dockmoid", "Dockmoid")
        self.runner = CommandRunner(self)
        self.simulate = simulate
        self.containers = []
        self.inspect_data = {}
        self.current_container = None
        self.active_mutations = set()
        self.list_command = None
        self.stats_command = None
        self.stats_generation = 0
        self.inventory_loaded = False
        self.inventory_epoch = 0
        self.diagnosis_pending = False
        self.doctor_generation = 0
        self.connection_generation = 0
        self.selection_generation = 0
        self.inspector_commands = []
        self.resource_generation = 0
        self.alert_started = {}
        self.alert_sent = set()
        self.previous_states = {}
        self.previous_health = {}
        self._restoring_selection = False
        self.activity_items = []
        self._quitting = False
        self.connection_blocked = False
        theme.apply(QApplication.instance(), theme_override or str(self.settings.value("theme", "system")))
        self._build_ui()
        try:
            validate_connection(str(self.settings.value("connection", "")))
        except ValueError as error:
            self.connection_blocked = True
            self.banner.setText(f"{error}. Replace the connection in Settings.")
            self.banner.show()
            self.engine_status.setText("Invalid connection")
            self.pages.widget(PAGES.index("Deploy")).setEnabled(False)
            self.pages.widget(PAGES.index("Doctor")).setEnabled(False)
        if self.simulate is not None:
            self.engine_status.setText("Simulation")
            self.compose_status.setText("Engine commands are disabled in simulation.")
            self.compose_validate.set_availability(False, self.compose_status.text())
            self.compose_deploy.set_availability(False, self.compose_status.text())
        self.tray = self._build_tray()
        self.quick_popup = QuickPopup(self)
        self.destroyed.connect(self.quick_popup.deleteLater)
        self._refresh_icons(QApplication.palette())
        QApplication.instance().paletteChanged.connect(self._refresh_icons)
        self.tray.setVisible(QSystemTrayIcon.isSystemTrayAvailable())
        self.tray_timer = QTimer(self)
        self.tray_timer.timeout.connect(self.check_tray)
        self.tray_timer.start(1200)
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self.refresh_containers)
        self.start_minimized = truth(self.settings.value("start_minimized", False))
        self._apply_controls()
        self.refresh_containers()

    def engine(self):
        name = str(self.settings.value("engine", "docker"))
        connection = str(self.settings.value("connection", ""))
        return Engine(name=name, connection=connection if name == "podman" else "", context=connection if name == "docker" else "")

    def _run(self, argv, callback, timeout_ms, *, current=None):
        generation = self.connection_generation

        def deliver(result):
            if self._quitting or generation != self.connection_generation:
                return
            if current is None or current():
                callback(result)

        if not self._quitting and self.simulate is None and not self.connection_blocked:
            return self.runner.run(argv, deliver, timeout_ms=timeout_ms)

    def _build_ui(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.symbols = {}
        self.toolbar = QFrame(objectName="toolbar")
        self.toolbar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.toolbar)
        rows = QVBoxLayout(self.toolbar)
        rows.setContentsMargins(GAP, TIGHT, GAP, TIGHT)
        rows.setSpacing(TIGHT)
        self.command_row = bar = QHBoxLayout()
        bar.setSpacing(TIGHT)
        rows.addLayout(bar)
        self.search_row = QHBoxLayout()
        self.search_row.setSpacing(TIGHT)
        rows.addLayout(self.search_row)

        def tool(title, symbol):
            button = QToolButton(objectName="tool")
            button.setText(title)
            button.setIconSize(QSize(16, 16))
            button.setMinimumSize(ROW, ROW)
            button.setAccessibleName(title)
            button.setToolTip(title)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.symbols[button] = symbol
            bar.addWidget(button)
            return button

        self.nav_buttons = {}
        for title, symbol in zip(PAGES, ("package", "package-plus", "hard-drive", "heart-pulse", "bell-ring")):
            button = tool(title, symbol)
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, page=title: self.show_page(page))
            self.nav_buttons[title] = button
        self.mode_divider = separator(SECTION)
        bar.addWidget(self.mode_divider)
        self.mode_buttons = [tool(name.title(), symbol) for name, symbol in zip(
            VIEW_MODES.values(), ("layout-list", "table-2", "folders", "layout-grid"))]
        self.tools_divider = separator(SECTION)
        bar.addWidget(self.tools_divider)
        self.view_tools = {}
        for title, symbol in (("View", "panel-right"), ("Detail", "eye"), ("Filter", "list-filter"), ("Sort", "arrow-down-wide-narrow")):
            button = tool(title, symbol)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            button.setMenu(QMenu(button))
            self.view_tools[title] = button
        view = self.view_tools["View"].menu()
        self.modes = self._choices(view, [mode.title() for mode in VIEW_MODES.values()], self._set_mode)
        for index, (button, action) in enumerate(zip(self.mode_buttons, self.modes), 1):
            action.setToolTip(f"{action.text()} view (Ctrl+{index})")
            button.setDefaultAction(action)
            self.symbols[action] = self.symbols.pop(button)
        view.addSeparator()
        self.positions = self._choices(view, ("Side inspector", "Bottom inspector", "Hide inspector"), self._position)
        self._automatic_position = True
        self.details = self._choices(self.view_tools["Detail"].menu(), DETAIL_LEVELS, self._set_detail)
        self.filters = self._choices(self.view_tools["Filter"].menu(), ("All", "Problems", "Running", "Paused", "Restarting", "Exited", "Created", "Dead"), self.model_filter)
        self.sorts = self._choices(self.view_tools["Sort"].menu(), ("Name", "State", "Project", "Image", "CPU", "Memory"), self.model_filter)
        self.clear_filter = QPushButton()
        self.clear_filter.setObjectName("clearContainerFilter")
        self.clear_filter.clicked.connect(self.filters[0].trigger)
        self.symbols[self.clear_filter] = "x"
        bar.addWidget(self.clear_filter)
        self.search_button = self._icon_button("Search containers (Ctrl+F)", "search", self._toggle_search)
        self.search_button.setText("Search")
        self.search_button.setCheckable(True)
        self.search_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        bar.addWidget(self.search_button)
        self._search_open = False
        self._compact_search = False
        self.search = QLineEdit()
        self.search.setObjectName("containerSearch")
        self.search.setAccessibleName("Filter containers")
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("Search containers (Ctrl+F)")
        self.search.setToolTip("Search names, IDs, projects, services, images, state or ports")
        self.search.setMaximumWidth(520)
        self.search.textChanged.connect(self.model_filter)
        bar.addStretch()
        bar.addWidget(self.search, 1)
        self.settings_button = tool("Settings", "sliders-horizontal")
        self.settings_button.clicked.connect(self.open_settings)
        self.pages = QStackedWidget()
        self.pages.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.pages.addWidget(self._containers_page())
        self.pages.addWidget(self._deploy_page())
        self.pages.addWidget(self._resources_page())
        self.pages.addWidget(self._doctor_page())
        self.pages.addWidget(self._activity_page())
        layout.addWidget(self.pages, 1)
        foot = strip(layout, "footer")
        foot.parentWidget().setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        foot.setContentsMargins(GAP, 2, GAP, 2)
        self.refresh_button = self._icon_button("Refresh inventory (F5)", "refresh-cw", self._refresh_inventory)
        foot.addWidget(self.refresh_button)
        self.count_labels = {}
        self.indicators = {}
        self.count_icons = {}
        for title in ("Running", "Stopped", "Created", "Problems", "Total"):
            if title == "Total":
                foot.addWidget(separator(SECTION))
            self.count_icons[title] = QLabel()
            self.count_icons[title].setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.indicators[title] = label("", "value")
            pair = QHBoxLayout()
            pair.setSpacing(TIGHT)
            pair.addWidget(self.count_icons[title])
            self.count_labels[title] = label(title, "caption")
            pair.addWidget(self.count_labels[title])
            pair.addWidget(self.indicators[title])
            foot.addLayout(pair)
        foot.addWidget(separator(SECTION))
        self.engine_name = label("", "value")
        self.connection_name = InspectorTitle()
        self.connection_name.setObjectName("caption")
        self.feedback = InspectorTitle()
        self.feedback.setObjectName("value")
        self.feedback.hide()
        self.engine_status = label("Connecting…", "status")
        self.engine_status.setWordWrap(False)
        self.lock_label = label("Read-only", "value")
        for widget in (self.engine_name, self.connection_name, self.engine_status, self.lock_label):
            foot.addWidget(widget, int(widget is self.connection_name))
        foot.addWidget(self.feedback, 1)
        self.usage_divider = separator(SECTION)
        foot.addWidget(self.usage_divider)
        self.meters = {}
        self.usage = {}
        for title in ("CPU", "RAM"):
            meter = QProgressBar()
            meter.setAccessibleName(f"Combined container {title}")
            meter.setFixedSize(38, 5)
            meter.setRange(0, 1000)
            meter.setTextVisible(False)
            self.meters[title] = meter
            self.usage[title] = label("", "value")
            foot.addWidget(self.usage[title])
            foot.addWidget(meter)
        self.setCentralWidget(root)
        self.statusBar().hide()
        self.statusBar().messageChanged.connect(self._show_feedback)
        self.show_page("Containers")
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
        QShortcut(QKeySequence("F5"), self, activated=self._refresh_inventory)
        QShortcut(QKeySequence("Escape"), self, activated=self._escape)
        QShortcut(QKeySequence("Ctrl+Shift+A"), self, activated=self._toggle_problems)
        for i, action in enumerate(self.modes, 1):
            QShortcut(QKeySequence(f"Ctrl+{i}"), self, activated=action.trigger)

    def _show_feedback(self, message):
        self.feedback.set_name(message)
        self.feedback.setVisible(bool(message))
        for field in (self.engine_name, self.connection_name, self.engine_status):
            field.setVisible(not message)

    def _icon_button(self, title, symbol, callback):
        button = QToolButton(objectName="tool")
        button.setAccessibleName(title)
        button.setToolTip(title)
        button.setAutoRaise(True)
        button.setMinimumSize(ROW, ROW)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.clicked.connect(callback)
        self.symbols[button] = symbol
        return button

    def _choices(self, menu, titles, callback):
        group = QActionGroup(menu)
        for i, title in enumerate(titles):
            action = menu.addAction(title)
            action.setCheckable(True)
            group.addAction(action)
            action.setChecked(i == 0)
            action.triggered.connect(lambda checked, index=i: callback(index))
        return group.actions()

    def _set_mode(self, index):
        self.show_page("Containers")
        self.settings.setValue("view_mode", self.modes[index].text().lower())
        self.model_filter()

    def _set_detail(self, level):
        if level != detail_level(self.settings):
            self.settings.setValue("detail_level", level)
        self.inventory.set_detail(level)
        self.container_table.verticalHeader().setDefaultSectionSize(max(ROW, self.fontMetrics().height() + GAP) + level * TIGHT)

    def _position(self, index):
        self._automatic_position = False
        if index != 2:
            self._orient_inspector(index == 1)
        self.inspector.setVisible(index != 2 and bool(self.current_container))

    def _orient_inspector(self, bottom):
        orientation = Qt.Orientation.Vertical if bottom else Qt.Orientation.Horizontal
        self.positions[int(bottom)].setChecked(True)
        if self.split.orientation() != orientation:
            self.split.setOrientation(orientation)
            self.split.setStretchFactor(0, 0 if bottom else 1)
            if bottom:
                self.split.setSizes([440, 560])
            else:
                self._size_sidebar()

    def _size_sidebar(self):
        if self.split.orientation() == Qt.Orientation.Vertical:
            return
        logs = self.inspect_tabs.currentWidget() is self.log_view
        preferred = min(460, max(390, self.inspect_tabs.tabBar().sizeHint().width() + 2 * GAP))
        width = self._side_width or (max(preferred, int(self.width() * .4)) if logs else preferred)
        self.split.setSizes([max(1, self.width() - width), width])

    def _remember_sidebar(self):
        if self.split.orientation() == Qt.Orientation.Horizontal:
            self._side_width = self.inspector.width()

    def _reveal_inspector(self):
        if self.positions[2].isChecked():
            self.positions[int(self.split.orientation() == Qt.Orientation.Vertical)].trigger()

    def _toggle_problems(self):
        self.show_page("Containers")
        self.filters[0 if self.filters[1].isChecked() else 1].trigger()

    def _escape(self):
        if self.pages.currentIndex():
            self.show_page("Containers")
        elif self.search.text() or self.search.hasFocus() or self._search_open:
            self._search_open = False
            self.search.clear()
            self._layout_search()
            (self.search_button if self.search_button.isVisible() else self.view_tools["Filter"]).setFocus()
        elif not self.filters[0].isChecked():
            self.filters[0].trigger()
        else:
            self._select(None)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._automatic_position:
            self._orient_inspector(self.width() < 940)
        self._layout_search()

    def _measure_toolbar(self):
        styles = Qt.ToolButtonStyle
        self._label_costs = []
        self._toolbar_minimum = 2 * GAP
        for group in (list(self.nav_buttons.values()), self.mode_buttons, list(self.view_tools.values()), [self.settings_button]):
            extra = 0
            for button in group:
                button.ensurePolished()
                button.setToolButtonStyle(styles.ToolButtonTextBesideIcon)
                labelled = button.sizeHint().width()
                button.setToolButtonStyle(styles.ToolButtonIconOnly)
                compact = max(ROW, button.sizeHint().width())
                self._toolbar_minimum += compact + TIGHT
                extra += labelled - compact
            self._label_costs.append((group, extra))
        self._toolbar_minimum += 2 * (self.mode_divider.sizeHint().width() + TIGHT)
        self._search_text_width = self.search.fontMetrics().horizontalAdvance(self.search.placeholderText()) + 2 * GAP
        self._search_reserve = max(12 * ROW, self._search_text_width)

    def _layout_footer(self):
        metrics = self.connection_name.fontMetrics()
        reserve = max(metrics.horizontalAdvance("Default"), min(12 * metrics.averageCharWidth(), self.connection_name.sizeHint().width()))
        status = self.engine_status.fontMetrics().horizontalAdvance("Engine unavailable")
        required = 2 * GAP + self.refresh_button.sizeHint().width() + self.engine_name.sizeHint().width() + reserve + status + 7 * GAP
        if not self.lock_label.isHidden():
            required += self.lock_label.sizeHint().width() + GAP
        room = self.width() - required
        for title in ("Total", "Running", "Problems", "Stopped", "Created"):
            cost = self.count_icons[title].sizeHint().width() + TIGHT + self.indicators[title].width() + GAP
            room -= cost
            self.count_icons[title].setVisible(room >= 0)
            self.indicators[title].setVisible(room >= 0)
        room -= sum(field.width() + GAP for field in self.usage.values()) + GAP
        for widget in (*self.usage.values(), self.usage_divider):
            widget.setVisible(room >= 0)
        room -= sum(caption.sizeHint().width() + TIGHT for caption in self.count_labels.values())
        for caption in self.count_labels.values():
            caption.setVisible(room >= 0)
        room -= sum(meter.width() + GAP for meter in self.meters.values())
        for meter in self.meters.values():
            meter.setVisible(room >= 0)

    def _layout_search(self):
        if not hasattr(self, "_label_costs"):
            return
        self._layout_footer()
        containers = self.pages.currentIndex() == 0
        filtered = not self.filters[0].isChecked()
        self.clear_filter.setVisible(containers and filtered)
        room = self.width() - self._toolbar_minimum
        if filtered:
            room -= self.clear_filter.sizeHint().width() + TIGHT
        compact = room < self._search_reserve + self._label_costs[0][1] // 2
        if compact and not self._compact_search:
            self._search_open = bool(self.search.text()) or self.search.hasFocus()
        self._compact_search = compact
        self.search_button.setVisible(containers and compact)
        self.search.setVisible(containers and (not compact or self._search_open))
        self.search_button.setChecked(bool(self.search.text()) or self._search_open)
        if compact:
            room -= self.search_button.sizeHint().width() + TIGHT
        wrap = containers and compact and room < self._search_text_width
        if wrap != (self.search_row.indexOf(self.search) >= 0):
            if wrap:
                self.search_row.addWidget(self.clear_filter)
                self.search_row.addWidget(self.search, 1)
            else:
                self.command_row.insertWidget(self.command_row.indexOf(self.search_button), self.clear_filter)
                self.command_row.insertWidget(self.command_row.indexOf(self.settings_button), self.search, 1)
        modes = containers and room >= 0
        room -= self._search_reserve
        for widget in (*self.mode_buttons, self.mode_divider):
            widget.setVisible(modes)
        for widget in (*self.view_tools.values(), self.tools_divider):
            widget.setVisible(containers)
        styles = Qt.ToolButtonStyle
        for group, cost in self._label_costs:
            show = room >= cost if containers else self.width() >= self._toolbar_minimum + self._label_costs[0][1]
            if show:
                room -= cost
            for button in group:
                button.setToolButtonStyle(styles.ToolButtonTextBesideIcon if show else styles.ToolButtonIconOnly)

    def _toggle_search(self):
        if self.search.isVisible():
            self._search_open = False
            self._layout_search()
            self.search_button.setFocus()
        else:
            self._focus_search()

    def _focus_search(self):
        if not self.pages.currentIndex():
            self._search_open = self._compact_search
            self._layout_search()
        for field in (self.search, self.resource_search, self.hub_query):
            if field.isVisible():
                field.setFocus(Qt.FocusReason.ShortcutFocusReason)
                field.selectAll()
                return

    def _refresh_inventory(self):
        if self.resource_kind.isVisible():
            self.refresh_resources()
        else:
            self.refresh_containers()

    def _refresh_icons(self, palette):
        color = palette.windowText().color()
        menu_ui.decorate(self.more_menu)
        if self.containers:
            self._refresh_service_icons()
        else:
            self.quick_popup.refresh_icons(color)
        dark = palette.window().color().lightness() < 128
        for title, symbol, light_ink, dark_ink in (
            ("Running", "circle-play", "#08754c", "#44d894"),
            ("Stopped", "circle-stop", "#b12c3c", "#ff8282"),
            ("Created", "circle-plus", "#136cb0", "#69baff"),
            ("Problems", "circle-alert", "#925500", "#ffc14d"),
            ("Total", "circle-ellipsis", "#455560", "#c1cfd9"),
        ):
            ink = QColor(dark_ink if dark else light_ink)
            self.count_icons[title].setPixmap(glyph(symbol, ink).pixmap(15, 15))
        for title, ink in (("CPU", "#18cada" if dark else "#007988"), ("RAM", "#df77ff" if dark else "#9236aa")):
            meter = self.meters[title]
            colours = meter.palette()
            colours.setColor(colours.ColorRole.Highlight, QColor(ink))
            meter.setPalette(colours)
        for button, symbol in self.symbols.items():
            if button.property("primary") == "true":
                artwork = glyph(symbol, palette.highlightedText().color())
                artwork.addPixmap(glyph(symbol, color).pixmap(32, 32), QIcon.Mode.Disabled)
            else:
                artwork = glyph(symbol, color)
            button.setIcon(artwork)
        for row in range(self.activity.count()):
            self._activity_icon(self.activity.item(row), palette)
        for i, symbol in enumerate(("eye", "scroll-text", "heart-pulse", "bell")):
            self.inspect_tabs.setTabIcon(i, glyph(symbol, color))
        for title, field in self.indicators.items():
            field.ensurePolished()
            field.setFixedWidth(field.fontMetrics().horizontalAdvance("888/888" if title == "Total" else "888") + TIGHT)
        for title, field in self.usage.items():
            field.ensurePolished()
            field.setFixedWidth(field.fontMetrics().horizontalAdvance(f"{title} 8888.88%") + TIGHT)
        self._measure_toolbar()
        self._layout_search()

    def _confirm_mutation(self, title, detail):
        engine = self.engine()
        connection = f"{engine.name.title()} · {connection_label(engine)}"
        if self._mutation_block():
            return QMessageBox.StandardButton.No
        answer = confirm(self, title, f"{detail}\n\nConnection: {connection}")
        return QMessageBox.StandardButton.No if self._mutation_block() or self._quitting else answer

    def _containers_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.banner = label("", "banner")
        self.banner.hide()
        layout.addWidget(self.banner)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split, 1)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.empty_state = EmptyState("No containers yet", "")
        self.inventory_status = label("Loading containers…", "status")
        self.inventory_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.inventory = InventoryView()
        self.inventory.selected.connect(self.select_id)
        self.inventory.action.connect(self._row_action)
        self.container_model = OrderedContainers(self, grouped=False)
        self.container_table = ContainerTable("Containers", self.container_model, (24, 22, 13, 21, 20))
        self.inventory.context_requested.connect(self._show_more)
        self.container_table.context_requested.connect(self._show_more)
        self.container_table.setItemDelegateForColumn(4, PortMappingDelegate(self.container_table))
        self.container_table.selectionModel().selectionChanged.connect(self.selection_changed)
        for view in (self.empty_state, self.inventory_status, self.inventory, self.container_table):
            left_layout.addWidget(view, 1)
        self.split.addWidget(left)
        self.inspector = QFrame(objectName="inspector")
        self.split.addWidget(self.inspector)
        right = QVBoxLayout(self.inspector)
        right.setContentsMargins(GAP, GAP, GAP, TIGHT)
        right.setSpacing(TIGHT)
        header = QHBoxLayout()
        header.setSpacing(GAP)
        self.art = QLabel()
        self.art.setFixedSize(44, 44)
        self.art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.art)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        self.selected_title = InspectorTitle()
        self.selected_image = InspectorTitle()
        self.selected_image.setObjectName("muted")
        identity = QHBoxLayout()
        identity.setSpacing(TIGHT)
        self.state_pill = Pill()
        identity.addWidget(self.selected_title)
        identity.addWidget(self.state_pill)
        identity.addStretch()
        titles.addLayout(identity)
        titles.addWidget(self.selected_image)
        header.addLayout(titles, 1)
        self.selected_title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.selected_title.setMinimumWidth(1)
        self.edit_icon_button = self._icon_button("Edit service icon", "pencil", lambda: self._customize_icon(False))
        self.edit_icon_button.setObjectName("editServiceIcon")
        self.edit_icon_button.setToolTip("Choose, replace or restore the service icon")
        header.addWidget(self.edit_icon_button)
        header.addWidget(self._icon_button("Close inspector", "x", lambda: self._select(None)))
        right.addLayout(header)
        bar = QHBoxLayout()
        bar.setSpacing(TIGHT)
        self.action_buttons = {}
        for key, symbol in (("start", "play"), ("stop", "square"), ("restart", "rotate-cw")):
            button = ActionButton(key.title())
            button.setMinimumHeight(ROW)
            self.symbols[button] = symbol
            button.clicked.connect(lambda checked=False, action=key: self.perform_action(action))
            self.action_buttons[key] = button
            bar.addWidget(button)
        self.more_button = QPushButton("More")
        self.more_button.setMinimumHeight(ROW)
        self._build_more_menu()
        bar.addWidget(self.more_button)
        bar.addStretch()
        self.inspector_refresh = self._icon_button("Refresh inspector", "refresh-cw", self.refresh_inspector)
        bar.addWidget(self.inspector_refresh)
        right.addLayout(bar)
        self.action_reason = label("")
        right.addWidget(self.action_reason)
        self.inspect_tabs = QTabWidget()
        self.inspect_tabs.setObjectName("inspectorTabs")
        self.inspect_tabs.setTabPosition(QTabWidget.TabPosition.North)
        self.overview = Overview()
        self.inspect_tabs.addTab(self.overview, "Overview")
        self.log_view = LogView(self.inspect_tabs)
        self.logs_text = self.log_view.editor
        self.inspect_tabs.addTab(self.log_view, "Logs")
        self.health_text = output_view("Health")
        self.events_text = output_view("Events")
        for view in (self.health_text, self.events_text):
            self.inspect_tabs.addTab(view, view.accessibleName())
        right.addWidget(self.inspect_tabs, 1)
        self.split.setStretchFactor(0, 1)
        self._side_width = None
        self.split.splitterMoved.connect(self._remember_sidebar)
        self.inspect_tabs.currentChanged.connect(self._size_sidebar)
        self._size_sidebar()
        self.inspector.hide()
        return page

    def _build_more_menu(self):
        self._menu_target = None
        menu = self.more_menu = QMenu(self.more_button)
        self.more_button.setMenu(menu)
        self.menu_actions = {}
        for key, title in (("start", "Start"), ("stop", "Stop"), ("restart", "Restart"),
                           ("pause", "Pause"), ("unpause", "Resume"), ("update", "Update"), ("apply", "Apply Compose")):
            item = menu.addAction(title)
            item.setData(key)
            self.menu_actions[key] = item
            self.action_buttons.setdefault(key, item)
        self.diagnose_button = menu.addAction("Diagnose container")
        menu.addSeparator()
        self.tab_actions = [menu.addAction(title) for title in ("Overview", "Logs", "Health", "Events")]
        self.refresh_action = menu.addAction("Refresh inspector")
        menu.addSeparator()
        copy = menu.addMenu("Copy")
        self.copy_actions = {copy.addAction("Name" if key == "Names" else key): key
                             for key in ("Names", "ID", "Image", "Project", "Service", "Ports")}
        icons = menu.addMenu("Customize Service Icon")
        self.choose_icon = icons.addAction("Choose Icon…")
        self.reset_icon = icons.addAction("Use Automatic Icon")
        menu.aboutToShow.connect(self._prepare_more)
        menu.triggered.connect(self._dispatch_more)
        menu_ui.decorate(menu)
        for item in self.menu_actions.values():
            item.setStatusTip(item.toolTip())

    def _selection_target(self):
        return (self.engine(), self.connection_generation, self.selection_generation,
                (self.current_container or {}).get("ID"))

    def _prepare_more(self):
        self._menu_target = self._selection_target()
        menu_ui.decorate(self.more_menu)
        record = self.current_container
        if record:
            self._update_action_state(record)
            icons = self._service_icons()
            self.choose_icon.setEnabled(self.edit_icon_button.isEnabled())
            self.reset_icon.setEnabled(icons is not None and icons.has_mapping(record))

    def _dispatch_more(self, item):
        if not self.current_container or not item.isEnabled() or not item.isVisible():
            return
        if self._menu_target is not None and self._menu_target != self._selection_target():
            return
        if item in self.copy_actions:
            value = self.current_container.get(self.copy_actions[item])
            if value:
                QApplication.clipboard().setText(str(value))
        elif item in self.tab_actions or item == self.refresh_action:
            self._reveal_inspector()
            if item == self.refresh_action:
                self.refresh_inspector()
            else:
                self.inspect_tabs.setCurrentIndex(self.tab_actions.index(item))
        elif item in (self.choose_icon, self.reset_icon):
            self._customize_icon(item == self.reset_icon)
        elif item == self.diagnose_button:
            self.diagnose_selected()
        elif item in self.menu_actions.values():
            self.perform_action(item.data())

    def _service_icons(self):
        if self.connection_blocked:
            return None
        try:
            return ServiceIcons(self.settings, self.engine())
        except ValueError:
            return None

    def _customize_icon(self, reset):
        icons = self._service_icons()
        if not icons or not self.current_container or self._quitting:
            return
        record = self.current_container
        target = self._selection_target()
        try:
            if not reset:
                picker = menu_ui.IconPicker(self, service_icon(record), has_custom=icons.has_mapping(record))
                try:
                    if picker.exec() != QDialog.DialogCode.Accepted:
                        return
                    if self._quitting or self.connection_blocked or target != self._selection_target():
                        return
                    if picker.remove_requested is True:
                        reset = True
                    elif isinstance(picker.prepared_icon, PreparedIcon):
                        replacement = icons.choose_prepared(record, picker.prepared_icon, original=picker.original)
                    elif isinstance(picker.selected_path, str) and picker.selected_path:
                        replacement = icons.choose(record, picker.selected_path, original=picker.original)
                    else:
                        return
                finally:
                    picker.deleteLater()
            if reset:
                if icons.shared_image_mapping(record):
                    buttons = QMessageBox.StandardButton
                    image = escape(record["Image"])
                    answer = QMessageBox.question(
                        self, "Reset shared service icon?",
                        f"Remove the custom icon mappings for this service and image <b>{image}</b>?<br><br>"
                        "The icons of all services using this image may change.",
                        buttons.Yes | buttons.Cancel, buttons.Cancel,
                    )
                    if answer != buttons.Yes or self._quitting or self.connection_blocked or target != self._selection_target():
                        return
                removed = icons.reset(record)
                self.containers = icons.apply_reset(self.containers, removed)
            else:
                self.containers = icons.apply_choice(self.containers, record, replacement)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Could not change service icon", escape(str(error)))
            return
        self._update_icon_views()

    def _decorate_rows(self, rows):
        icons = self._service_icons()
        if icons:
            return [icons.decorate(row) for row in rows]
        return [{k: v for k, v in row.items() if k not in ("_service_icon", "_service_icon_key")} for row in rows]

    def _refresh_service_icons(self):
        self.containers = self._decorate_rows(self.containers)
        self._update_icon_views()
        self.inventory.refresh_icons()

    def _update_icon_views(self):
        self.model_filter()
        if self.resource_table.selectionModel().hasSelection():
            self._resource_selection()
        self.quick_popup.refresh_rows()

    def _deploy_page(self):
        self.deploy_tabs = QTabBar()
        self.deploy_tabs.setAccessibleName("Deployment step")
        self.deploy_tabs.setExpanding(False)
        self.deploy_hint = label("", "caption")
        page, layout = page_layout("Deploy", self.deploy_tabs, self.deploy_hint)
        stack = QStackedWidget()
        layout.addWidget(stack, 1)
        for title, panel in (("Find Image", self._find_image()), ("Configure", self._configure_image()),
                             ("Local Compose", self._local_compose())):
            self.deploy_tabs.addTab(title)
            stack.addWidget(panel)
        self.deploy_tabs.currentChanged.connect(stack.setCurrentIndex)
        return page

    def _find_image(self):
        panel, fields = panel_layout()
        hub_row = QHBoxLayout()
        self.hub_query = QLineEdit()
        self.hub_query.setAccessibleName("Docker Hub search")
        self.hub_query.setClearButtonEnabled(True)
        self.hub_query.setPlaceholderText("Search Docker Hub images")
        self.hub_search_button = ActionButton("Search", primary=True)
        self.hub_query.setMinimumHeight(self.hub_search_button.minimumHeight())
        self.hub_search_button.clicked.connect(self.search_hub)
        hub_row.addWidget(self.hub_query, 1)
        hub_row.addWidget(self.hub_search_button)
        fields.addLayout(hub_row)
        self.hub_query.returnPressed.connect(self.search_hub)
        guidance = "Search uses the network and does not pull images."
        self.hub_query.setToolTip(guidance)
        self.hub_query.setAccessibleDescription(guidance)
        self.hub_status = label(guidance)
        fields.addWidget(self.hub_status)
        self.hub_cards = HubCards()
        self.hub_cards.selected.connect(self._configure_reference)
        self.hub_cards.similar.connect(self._similar_images)
        fields.addWidget(self.hub_cards, 1)
        if self.simulate is not None:
            self._sample_images("")
        return panel

    def _sample_images(self, query):
        samples = (("nginx", "Web server and reverse proxy"), ("caddy", "Web server with automatic HTTPS"),
                   ("postgres", "PostgreSQL database"), ("redis", "In-memory data store"),
                   ("linuxserver/sonarr", "TV series manager"))
        self.hub_cards.set_results([{"Name": name, "Description": description, "Official": "/" not in name,
                                     "Stars": stars, "Pulls": pulls}
                                    for (name, description), stars, pulls in zip(samples, (21000, 1300, 12000, 9000, 1700),
                                                                                 (1000000000, 95000000, 810000000, 900000000, 120000000))
                                    if query.casefold() in name])
        self.hub_status.setText("Simulation · Sample images only. No network requests.")

    def _similar_images(self, name):
        self.hub_query.setText(name)
        self.search_hub()

    def _configure_image(self):
        panel, layout = panel_layout("Compose preview")
        form = form_layout()
        self.image_input = QLineEdit()
        self.image_input.setPlaceholderText("docker.io/library/nginx:stable")
        self.preview_service = QLineEdit("web")
        form.addRow("Image and optional tag", self.image_input)
        form.addRow("Service", self.preview_service)
        layout.addLayout(form)
        self.preview = output_view("Generated Compose YAML")
        self.preview.setPlaceholderText("Select an image in Find Image or enter a Docker Hub reference above.")
        layout.addWidget(self.preview, 1)
        controls = QHBoxLayout()
        self.preview_status = label("")
        controls.addWidget(self.preview_status, 1)
        self.copy_preview = QPushButton("Copy YAML")
        self.save_preview = QPushButton("Save as…")
        self.symbols[self.copy_preview] = "copy"
        self.symbols[self.save_preview] = "save"
        self.copy_preview.clicked.connect(self.copy_compose_preview)
        self.save_preview.clicked.connect(self.save_compose_preview)
        controls.addWidget(self.copy_preview)
        controls.addWidget(self.save_preview)
        layout.addLayout(controls)
        self.image_input.textChanged.connect(self._update_preview)
        self.preview_service.textChanged.connect(self._update_preview)
        return panel

    def _configure_reference(self, reference):
        self.image_input.setText(reference)
        self.preview_service.setText(reference.rsplit("/", 1)[-1])
        self.deploy_tabs.setCurrentIndex(1)
        self.image_input.setFocus()

    def _preview_text(self):
        image = self.image_input.text().strip().removeprefix("docker.io/")
        service = self.preview_service.text().strip()
        part = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
        if len(image) > 245 or not re.fullmatch(rf"(?:{part}/)?{part}(?::[a-zA-Z0-9_][a-zA-Z0-9_.-]{{0,127}})?", image):
            return ""
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", service):
            return ""
        return f'services:\n  "{service}":\n    image: "docker.io/{image}"\n'

    def _update_preview(self):
        content = self._preview_text()
        self.preview.setPlainText(content)
        reason = "" if content else "Enter a valid Docker Hub image and service name."
        self.copy_preview.setEnabled(bool(content))
        self.save_preview.setEnabled(bool(content) and not self._mutation_block())
        self.save_preview.setToolTip(self._mutation_block() or reason or "Save to a new YAML file")
        self.preview_status.setText(reason or self._mutation_block() or "Preview only. No image will be pulled.")

    def copy_compose_preview(self):
        if content := self._preview_text():
            QApplication.clipboard().setText(content)
            self.preview_status.setText("Copied Compose YAML.")

    def save_compose_preview(self):
        content = self._preview_text()
        if not content or self._mutation_block():
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save a new Compose file", "compose.yaml", "Compose files (*.yaml *.yml)")
        if not path or self._mutation_block() or content != self._preview_text():
            return
        if Path(path).suffix.lower() not in (".yml", ".yaml"):
            self.preview_status.setText("Choose a .yaml or .yml filename.")
            return
        try:
            with Path(path).open("x", encoding="utf-8") as file:
                file.write(content)
        except FileExistsError:
            self.preview_status.setText("File already exists. Choose a new filename.")
        except OSError:
            self.preview_status.setText("Save failed. Check the folder and permissions.")
        else:
            self.preview_status.setText("Saved. Open the file in Local Compose to validate it.")

    def _local_compose(self):
        panel, fields = panel_layout("Start one service from a trusted local file")
        self.compose_generation = 0
        self.deploy_phase = None
        grid = QGridLayout()
        grid.setColumnStretch(0, 1)
        grid.setSpacing(GAP)
        self.compose_file = QLineEdit()
        self.compose_file.setAccessibleName("Compose file")
        self.compose_file.setPlaceholderText("Select a local compose.yaml")
        choose = QPushButton("Browse…")
        self.symbols[choose] = SYMBOLS["Browse"]
        choose.clicked.connect(self.choose_compose)
        self.load_services = QPushButton("Load services")
        self.load_services.clicked.connect(self._load_services)
        self.compose_services = QComboBox()
        self.compose_services.setEditable(True)
        self.compose_services.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.compose_services.setAccessibleName("Compose services")
        self.compose_service_input = self.compose_services.lineEdit()
        self.compose_service_input.setAccessibleName("Compose service name")
        self.compose_service_input.setPlaceholderText("Service name")
        self.compose_validate = ActionButton("Validate Compose")
        self.compose_validate.clicked.connect(self.validate_compose)
        self.compose_deploy = ActionButton("Create and start service", primary=True)
        self.compose_deploy.clicked.connect(self.deploy_compose)
        for row, controls in enumerate(((self.compose_file, choose, self.load_services),
                                        (self.compose_services, self.compose_validate, self.compose_deploy))):
            for column, control in enumerate(controls):
                control.setMinimumHeight(self.compose_deploy.minimumHeight())
                grid.addWidget(control, row, column)
        fields.addLayout(grid)
        self.compose_status = label("Only this service will start. Configuration output stays private.")
        fields.addWidget(self.compose_status)
        fields.addStretch()
        self.compose_file.textChanged.connect(self._reset_services)
        self.compose_service_input.textChanged.connect(self._compose_edited)
        return panel

    def _set_deploy_phase(self, phase):
        self.deploy_phase = phase
        reason = self._mutation_block() or phase or ""
        self.compose_deploy.set_availability(not reason, reason)
        can_validate = self.simulate is None and not self.connection_blocked and phase != VALIDATING
        self.load_services.setEnabled(can_validate)
        self.compose_validate.set_availability(can_validate, "" if can_validate else reason)

    def _compose_edited(self):
        self.compose_generation += 1
        if self.deploy_phase == VALIDATING:
            self._set_deploy_phase(None)
        self.compose_status.setText("Only this service will start. Configuration output stays private.")

    def _reset_services(self):
        self.compose_services.clear()
        self.compose_service_input.clear()
        self._compose_edited()

    def _load_services(self):
        if self.simulate is not None or self.connection_blocked or self.deploy_phase == VALIDATING:
            return
        try:
            command = compose_config_command(self.engine(), self.compose_file.text(), "web")
        except ValueError as error:
            self.compose_status.setText(str(error))
            return
        self._request_validation(command, self._services_received)

    def _request_validation(self, command, callback):
        self.compose_generation += 1
        generation = self.compose_generation
        self.compose_status.setText("Validating Compose configuration…")
        self._run(command, callback, timeout_ms=60000, current=lambda: generation == self.compose_generation)

    def _services_received(self, result):
        if result.state != "ok":
            self.compose_status.setText("Could not list services. Check the file and engine connection.")
            return
        names = [name for name in result.stdout.decode(errors="replace").splitlines() if SERVICE_NAME.fullmatch(name)]
        self.compose_services.clear()
        self.compose_services.addItems(names)
        self.compose_status.setText("Choose a service to validate or start." if names else "No services found.")

    def _resources_page(self):
        self.resource_records = []
        self.resource_kind = QTabBar()
        self.resource_kind.setExpanding(False)
        self.resource_kind.setAccessibleName("Resource type")
        for title in RESOURCE_KINDS:
            self.resource_kind.addTab(title)
        self.resource_kind.currentChanged.connect(self._switch_resource_kind)
        self.resource_search = QLineEdit()
        self.resource_search.setClearButtonEnabled(True)
        self.resource_search.setAccessibleName("Search resources")
        self.resource_search.textChanged.connect(self._filter_resources)
        self.resource_refresh = QPushButton("Refresh")
        self.symbols[self.resource_refresh] = SYMBOLS["Refresh"]
        self.resource_refresh.clicked.connect(self.refresh_resources)
        self.resource_remove = ActionButton("Remove selected…")
        self.resource_remove.setProperty("danger", "true")
        self.symbols[self.resource_remove] = SYMBOLS["Remove"]
        self.resource_refresh.setMinimumHeight(self.resource_remove.minimumHeight())
        self.resource_search.setMinimumHeight(self.resource_remove.minimumHeight())
        self.resource_remove.setEnabled(False)
        self.resource_remove.clicked.connect(self.remove_resource)
        page, layout = page_layout("Resources", self.resource_kind, self.resource_search,
                                   self.resource_refresh, self.resource_remove)
        self.resource_model = RecordModel(self)
        self.resource_table = InventoryTable("Engine resources", self.resource_model, (46, 34, 20))
        self.resource_table.selectionModel().selectionChanged.connect(self._resource_selection)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self.resource_table)
        self.resource_details = ResourceDetails()
        self.resource_details.open_container.connect(self.open_container)
        self.resource_details.hide()
        split.addWidget(self.resource_details)
        split.setStretchFactor(0, 1)
        split.setSizes([self.width() - 344, 344])
        layout.addWidget(split, 1)
        self.resource_status = label("", "status")
        self.resource_status.setContentsMargins(GAP, 0, GAP, 0)
        layout.addWidget(self.resource_status)
        return page

    def _doctor_page(self):
        self.run_checks = ActionButton("Run engine checks", primary=True)
        self.symbols[self.run_checks] = SYMBOLS["Doctor"]
        self.run_checks.clicked.connect(self.run_doctor)
        self.export_button = ActionButton("Export redacted report…")
        self.symbols[self.export_button] = SYMBOLS["Export"]
        self.export_button.set_availability(False, "Run checks or diagnose a container first.")
        self.export_button.clicked.connect(self.export_report)
        self.doctor_summary = label("", "value")
        page, layout = page_layout("Doctor", self.doctor_summary, self.run_checks, self.export_button)
        self.doctor_text = output_view("Diagnostic report")
        self.doctor_text.textChanged.connect(self._report_changed)
        self.doctor_text.hide()
        self.doctor_hint = label("", "status")
        self.doctor_hint.setContentsMargins(GAP, TIGHT, GAP, TIGHT)
        layout.addWidget(self.doctor_hint)
        self.findings_status = label("Container inventory unavailable. Refresh to check for findings.", "banner")
        layout.addWidget(self.findings_status)
        self.findings = DoctorFindings()
        self.findings.open_container.connect(self._open_finding)
        self.findings.view_logs.connect(lambda identifier: self._open_finding(identifier, logs=True))
        self.findings.diagnose.connect(self._diagnose_container)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        self.findings.setContentsMargins(PAGE, GAP, PAGE, PAGE)
        split.addWidget(self.findings)
        split.addWidget(self.doctor_text)
        split.setSizes([440, 540])
        layout.addWidget(split, 1)
        return page

    def _activity_page(self):
        self.clear_activity = QPushButton("Clear activity")
        self.clear_activity.clicked.connect(self._clear_activity)
        self.clear_activity.setEnabled(False)
        self.symbols[self.clear_activity] = "list-x"
        self.activity_summary = label("", "caption")
        page, layout = page_layout("Activity", self.activity_summary, self.clear_activity)
        self.activity_empty = EmptyState("No activity yet", "")
        self.activity_empty.layout().setAlignment(Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.activity_empty, 1)
        self.activity = QListWidget()
        self.activity.setAccessibleName("Session activity")
        self.activity.setAlternatingRowColors(True)
        self.activity.setSpacing(1)
        self.activity.setIconSize(QSize(16, 16))
        self.activity.setWordWrap(True)
        self.activity.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.activity, 1)
        self.activity.hide()
        self.activity.itemClicked.connect(self._open_activity)
        self.activity.itemActivated.connect(self._open_activity)
        return page

    def show_page(self, page):
        index = PAGES.index(page)
        self.pages.setCurrentIndex(index)
        for name, button in self.nav_buttons.items():
            button.setChecked(name == page)
        self._layout_search()
        if page == "Resources":
            self.refresh_resources()
        if page == "Doctor":
            self._update_findings()
        if page == "Activity":
            self._update_activity_status()

    def _update_activity_status(self):
        count = self.activity.count()
        self.activity_summary.setText(f"{count} session events · Newest first" if count else "This session")
        if count:
            return
        if self.connection_blocked:
            detail = "Invalid connection. Open Settings to replace it."
        elif self.simulate is not None:
            detail = "Simulation · Sample containers only. Live monitoring is off."
        elif self.inventory_loaded:
            engine = self.engine()
            detail = (f"Connected to {engine.name.title()} · {connection_label(engine)}\n"
                      f"Monitoring {len(self.containers)} containers every {self._poll_interval()} s. "
                      "State changes, alerts and completed actions appear here.")
        elif self.banner.isHidden():
            detail = "Connecting to the engine…"
        else:
            detail = "Engine unavailable. Check Settings and press F5 to retry."
        self.activity_empty.detail.setText(detail)

    def model_filter(self, *_args, refresh_inspector=False):
        query = self.search.text().strip().casefold()
        fields = ("ID", "Names", "Project", "Service", "Image", "State", "Status", "Health", "Ports", "Networks", "Mounts")
        state = next(a.text().lower() for a in self.filters if a.isChecked())
        sort = next(a.text() for a in self.sorts if a.isChecked())
        self.clear_filter.setText(state.title())
        self.clear_filter.setAccessibleName(f"Clear {state} filter")
        self.clear_filter.setToolTip(self.clear_filter.accessibleName())
        self._layout_search()
        self.view_tools["Filter"].setToolTip(f"Filter: {state.title()} (Ctrl+Shift+A for problems)")
        self.view_tools["Filter"].setCheckable(state != "all")
        self.view_tools["Filter"].setChecked(state != "all")
        self.view_tools["Sort"].setToolTip(f"Sort by {sort}")
        rows = self.containers
        if state == "problems":
            rows = [r for r in rows if problem(r)]
        elif state != "all":
            rows = [r for r in rows if r.get("State") == state]
        if query:
            rows = [r for r in rows if any(query in str(r.get(k, "")).casefold() for k in fields)]
        if sort in ("CPU", "Memory"):
            rows = sorted(rows, key=lambda r: r.get(sort, -1), reverse=True)
        else:
            key = "Names" if sort == "Name" else sort
            rows = sorted(rows, key=lambda r: (r.get(key, "").casefold(), r.get("Names", "").casefold()))
        self.visible_records = {r["ID"]: r for r in rows}
        mode = next(a.text().lower() for a in self.modes if a.isChecked())
        self.view_tools["View"].setToolTip(f"View: {mode.title()} (Ctrl+1–4)")
        if mode == "table":
            if rows != getattr(self, "table_rows", None):
                self._restoring_selection = True
                self.container_model.set_containers(rows)
                self.table_rows = rows
                self._restoring_selection = False
        else:
            self.inventory.set_mode(mode)
            self.inventory.set_records(rows)
        self._update_empty_state()
        selected = (self.current_container or {}).get("ID")
        self._select(self.visible_records.get(selected), force=refresh_inspector)
        self._update_footer(len(rows))

    def _update_footer(self, visible):
        total = len(self.containers)
        counts = {
            "Running": sum(r.get("State") == "running" for r in self.containers),
            "Stopped": sum(r.get("State") in ("exited", "dead", "stopped") for r in self.containers),
            "Created": sum(r.get("State") == "created" for r in self.containers),
            "Problems": sum(map(problem, self.containers)),
            "Total": f"{visible}/{total}" if visible != total else total,
        }
        for title, value in counts.items():
            caption = self.indicators[title]
            caption.setText(str(value))
            hint = f"{title}: {value}" if title != "Total" else f"{visible} shown of {total} containers"
            caption.setAccessibleName(hint)
            caption.setToolTip(hint)
            self.count_icons[title].setToolTip(hint)
        for field, title in (("CPU", "CPU"), ("Memory", "RAM")):
            values = [r[field] for r in self.containers if field in r and r.get("State") == "running"]
            value = sum(values)
            self.usage[title].setText(f"{title} {value:.2f}%" if values else f"{title} —")
            self.meters[title].setValue(round(min(value, 100) * 10))
            hint = f"Sum of {len(values)} running container percentages. Meter capped at 100%."
            self.meters[title].setToolTip(hint)
            self.usage[title].setToolTip(hint)

    def _update_empty_state(self):
        empty = not self.visible_records
        filtered = bool(self.containers)
        self.empty_state.title.setText("No containers match" if filtered else "No containers yet")
        detail = "The engine is connected. Refresh after creating a container."
        if filtered:
            detail = "Clear the filter or try another name, image, state or port."
        elif self.simulate is not None:
            detail = "This simulation has no containers."
        self.empty_state.detail.setText(detail)
        self.empty_state.setVisible(empty and self.inventory_loaded and self.banner.isHidden())
        self.inventory_status.setVisible(empty and (not self.inventory_loaded or not self.banner.isHidden()))
        self.inventory_status.setText("Loading containers…" if self.banner.isHidden() else "Inventory unavailable. Check Settings and refresh.")
        table = self.modes[1].isChecked()
        self.container_table.setVisible(not empty and table)
        self.inventory.setVisible(not empty and not table)

    def selected_record(self):
        return self.current_container

    def selection_changed(self, *_args):
        if self._restoring_selection or not self.modes[1].isChecked():
            return
        rows = self.container_table.selectionModel().selectedRows()
        self._select(self.container_model.record_at(rows[0].row()) if rows else None)

    def _open_finding(self, identifier, *, logs=False):
        if self.inventory_loaded and not self.connection_blocked and not self._quitting:
            self.open_container(identifier, tab=self.log_view if logs else self.overview)

    def open_container(self, identifier, *, tab=None):
        if not identifier or not any(r["ID"] == identifier for r in self.containers):
            self.statusBar().showMessage("Container is no longer in this inventory.", 5000)
            return
        self.show_page("Containers")
        self.search.clear()
        self.filters[0].trigger()
        self._reveal_inspector()
        self.select_id(identifier)
        self.inspect_tabs.setCurrentWidget(tab or self.overview)

    def select_id(self, identifier):
        self._select(self.visible_records.get(identifier))

    def _row_action(self, identifier, verb):
        if identifier not in self.visible_records:
            return
        if verb == "more":
            self._show_more(identifier, QCursor.pos())
        else:
            self.select_id(identifier)
            self.perform_action(verb)

    def _show_more(self, identifier, point):
        if not identifier or identifier not in self.visible_records:
            return
        self.select_id(identifier)
        if not self.more_menu.isVisible():
            self.more_menu.popup(point)

    def refresh_inspector(self):
        self._select(self.current_container, force=True)

    def _select(self, record, *, force=False):
        identifier = record["ID"] if record else None
        if self.modes[1].isChecked():
            self._restoring_selection = True
            table = self.container_table
            if not record:
                table.clearSelection()
            elif not table.selectionModel().hasSelection() or self.container_model.record_at(table.currentIndex().row()) != record:
                table.selectRow(list(self.visible_records).index(identifier))
            self._restoring_selection = False
        else:
            self.inventory.select_id(identifier)
        visible = bool(record) and not self.positions[2].isChecked()
        opening = visible and self.inspector.isHidden()
        self.inspector.setVisible(visible)
        if opening:
            QTimer.singleShot(0, self, self._reveal_selection)
        old = self.current_container
        if record is None and old is None and hasattr(self, "compose_path"):
            return
        if not force and record and old and identifier == old["ID"] and inventory_state(old) == inventory_state(record):
            self.current_container = record
            self._update_action_state(record)
            return
        self.more_menu.hide()
        self.selection_generation += 1
        for command in self.inspector_commands:
            if command.state == "running":
                command.cancel()
        self.inspector_commands.clear()
        self.current_container = record
        self.inspect_data = {}
        self.compose_path = self.compose_service = self.compose_project = ""
        self.compose_unavailable = "Update and Apply need one local Compose file, project and service."
        live = bool(record) and self.inventory_loaded and self.simulate is None and not self.connection_blocked
        self.diagnose_button.setEnabled(live)
        self.inspector_refresh.setEnabled(live)
        self.refresh_action.setEnabled(live)
        self.log_view.clear()
        for view in (self.health_text, self.events_text):
            view.clear()
        for view in (self.logs_text, self.health_text, self.events_text):
            view.setPlaceholderText("Inspection is disabled in simulation." if record and self.simulate is not None else "")
        if not record:
            self.overview.clear()
            self.selected_title.set_name("")
            self.selected_image.set_name("")
            self.art.clear()
            for button in (*self.action_buttons.values(), *self.menu_actions.values()):
                button.setEnabled(False)
            return
        self._update_action_state(record)
        if live:
            self.load_inspector(record)

    def _reveal_selection(self):
        if not self.current_container or not self.inspector.isVisible():
            return
        if self.container_table.isVisible():
            self.container_table.scrollTo(self.container_table.currentIndex())
        else:
            row = self.inventory.focusWidget()
            if row and getattr(row, "identifier", None) == self.current_container["ID"]:
                self.inventory.ensureWidgetVisible(row, 0, 4)

    def _update_pill(self, record):
        state, health = inventory_state(record)
        inspected = self.inspect_data.get("State") or {}
        if not health:
            health = str((inspected.get("Health") or {}).get("Status", "")).casefold()
        self.state_pill.set_state("unhealthy" if state == "running" and health == "unhealthy" else state)

    def _update_action_state(self, record):
        self.selected_title.set_name(record.get("Names") or record.get("ID", "Container"))
        self._update_pill(record)
        self.selected_image.set_name(record.get("Image", ""))
        named = record.get("Names") or (record.get("Project") and record.get("Service"))
        self.edit_icon_button.setEnabled(bool(named) and self._service_icons() is not None)
        self.art.setPixmap(service_icon(record).pixmap(36, 36))
        self.overview.set_record(record, self.inspect_data)
        busy = record["ID"] in self.active_mutations
        actions = available_actions(record)
        blocked = self._inventory_block() or ("Another operation is in progress" if busy else "")
        compose_ready = bool(self.compose_path and self.compose_service and self.compose_project)
        for key in ("update", "apply"):
            actions[key] = (compose_ready, "" if compose_ready else self.compose_unavailable)
        for item, field in self.copy_actions.items():
            item.setVisible(bool(record.get(field)))
        for key, item in self.menu_actions.items():
            button = self.action_buttons[key]
            enabled, reason = actions[key]
            if not enabled and record.get("State") in ("paused", "dead", "restarting") and key == "start":
                reason = f"Container is {record['State']}"
            visible = enabled or key in ("update", "apply")
            item.setEnabled(enabled and not blocked)
            item.setVisible(visible)
            item.setToolTip(blocked or reason or item.statusTip())
            if isinstance(button, ActionButton):
                button.set_availability(enabled and not blocked, blocked or reason or button.text())
                button.setVisible(visible)
        self.action_reason.setText(blocked or ("" if compose_ready else self.compose_unavailable))
        self.action_reason.setVisible(bool(self.action_reason.text()))

    def _inventory_block(self):
        return self._mutation_block() or ("" if self.inventory_loaded else "Refresh the container inventory first.")

    def _mutation_block(self):
        if truth(self.settings.value("read_only", False)):
            return "Read-only mode is enabled in Settings."
        if self.simulate is not None:
            return "Engine commands are disabled in simulation."
        if self.connection_blocked:
            return "Replace the invalid connection in Settings."
        return ""

    def load_inspector(self, record):
        identifier = record.get("ID", "")
        if not identifier:
            return
        self.log_view.set_logs("Loading recent logs…")
        self.health_text.setPlainText("Loading health state…")
        self.events_text.setPlainText("Loading recent events…")
        engine = self.engine()
        self._inspect_command(engine.argv(["logs", "--timestamps", "--tail", "150", identifier]), lambda result: self._show_text(self.logs_text, result))
        self._inspect_command(engine.argv(["inspect", identifier]), lambda result: self._inspect_result(result, record))
        since = str(max(0, int(time.time()) - 3600))
        self._inspect_command(engine.argv(["events", "--since", since, "--until", str(int(time.time())), "--filter", f"container={identifier}", "--format", "{{json .}}"]), lambda result: self._show_text(self.events_text, result))

    def _inspect_command(self, argv, callback):
        generation = self.selection_generation
        command = self._run(argv, callback, timeout_ms=12000, current=lambda: generation == self.selection_generation)
        if command is not None:
            self.inspector_commands.append(command)

    @staticmethod
    def _log_text(result):
        return b"\n".join(stream for stream in (result.stdout, result.stderr) if stream).decode(errors="replace")

    def _show_text(self, widget, result):
        if widget is self.logs_text and result.state == "ok":
            text = self._log_text(result).strip()
        else:
            text = result.stdout.decode(errors="replace").strip() if result.state == "ok" else result.stderr.decode(errors="replace").strip()
        output = text or ("No output." if result.state == "ok" else f"Command {result.state}.")
        if widget is self.logs_text:
            self.log_view.set_logs(output)
        else:
            widget.setPlainText(output)

    @staticmethod
    def _decode_inspection(result):
        if result.state != "ok":
            return None
        try:
            values = json.loads(result.stdout)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None
        if not isinstance(values, list) or not values or not isinstance(values[0], dict):
            return None
        data = values[0]
        state = data.get("State")
        config = data.get("Config") or {}
        if not isinstance(state, dict) or not isinstance(config, dict):
            return None
        if not isinstance(state.get("Health") or {}, dict) or not isinstance(config.get("Labels") or {}, dict):
            return None
        return data

    def _inspect_result(self, result, record):
        self.inspect_data = self._decode_inspection(result) or {}
        if not self.inspect_data:
            message = "Inspection response is invalid." if result.state == "ok" else f"Inspect command {result.state}."
            self.health_text.setPlainText(result.stderr.decode(errors="replace").strip() or message)
            return
        self._update_action_state(self.current_container)
        state = self.inspect_data.get("State") or {}
        health = state.get("Health") or {}
        labels = (self.inspect_data.get("Config") or {}).get("Labels") or {}
        path = str(labels.get("com.docker.compose.project.config_files") or "")
        self.compose_service = str(labels.get("com.docker.compose.service") or "")
        self.compose_project = str(labels.get("com.docker.compose.project") or "")
        workdir = labels.get("com.docker.compose.project.working_dir", "")
        health_summary = {
            "Name": self.inspect_data.get("Name", record.get("Names", "")),
            "State": state.get("Status", record.get("State", "unknown")),
            "Exit code": state.get("ExitCode", "unknown"),
            "Health": health.get("Status", "No health check configured"),
            "Started": state.get("StartedAt", ""),
            "Finished": state.get("FinishedAt", ""),
            "Compose service": self.compose_service or "Not Compose managed",
            "Compose working directory": workdir,
        }
        self.health_text.setPlainText("\n".join(f"{key}: {value}" for key, value in health_summary.items() if value not in ("", None)))
        if not path or "," in path or not self.compose_service or not self.compose_project:
            return
        engine = self.engine()

        def checked(result):
            endpoint = result.stdout.strip() if result.state == "ok" else b""
            if endpoint.startswith((b"unix://", b"npipe://")):
                self.compose_path = path
            else:
                self.compose_unavailable = "Update and Apply need a verified local Compose file."
            self._update_action_state(self.current_container)

        if engine.name == "docker":
            self._inspect_command(engine.argv(["context", "inspect", "--format", "{{.Endpoints.docker.Host}}"]), checked)
        elif not engine.connection and not os.getenv("CONTAINER_HOST") and not os.getenv("CONTAINER_CONNECTION"):
            self.compose_path = path
            self._update_action_state(self.current_container)
        else:
            self.compose_unavailable = "Update and Apply are disabled for remote Podman connections."
            self._update_action_state(self.current_container)

    def refresh_containers(self):
        if self.connection_blocked or self.list_command is not None:
            return
        if self.simulate is not None:
            self._containers_received(self._simulated_rows(), None)
            return
        self.list_command = self._run(list_command(self.engine()), self._containers_received, timeout_ms=12000)

    def _simulated_rows(self):
        states = ("running", "running", "exited", "paused", "restarting")
        services = ("caddy", "pihole", "lidarr", "portainer", "syncthing", "postgres", "redis", "nginx")
        rows = []
        for index in range(self.simulate):
            state = states[index % len(states)]
            service = services[index % len(services)]
            row = {"ID": f"{index + 1:064x}", "Names": f"service-{index:03d}", "Image": f"example/{service}:latest",
                   "State": state, "Status": "Up 2 hours" if state == "running" else state, "Ports": "8080/tcp",
                   "Service": service, "Project": f"stack-{index // len(services)}", "Networks": "media_net",
                   "Mounts": f"{service}_data"}
            if state == "running":
                row.update(CPU=2.4, Memory=1.2)
            rows.append(row)
        return rows

    def _update_findings(self):
        available = self.simulate is None and not self.connection_blocked
        reason = "Replace the invalid connection in Settings." if self.connection_blocked else "Engine checks are disabled in simulation."
        self.run_checks.set_availability(available, "" if available else reason)
        running = sum(row.get("State") == "running" for row in self.containers)
        self.doctor_summary.setText(f"{len(self.containers)} containers · {running} running" if self.inventory_loaded else "")
        if not self.doctor_text.toPlainText():
            self.doctor_hint.setText("Run engine checks to verify access and collect a redacted report." if available else reason)
        self.findings_status.setVisible(not self.inventory_loaded)
        self.findings.setVisible(self.inventory_loaded)
        self.findings.set_diagnosis_enabled(self.inventory_loaded and self.simulate is None and not self.connection_blocked)
        self.findings.set_records(self.containers if self.inventory_loaded else [])

    def _inventory_failed(self, detail):
        self.inventory_loaded = False
        self.inventory_epoch += 1
        if self.diagnosis_pending:
            self.doctor_generation += 1
            self.diagnosis_pending = False
            self.doctor_hint.setText("Refresh the inventory before retrying diagnosis.")
            self.doctor_text.setPlainText("Diagnosis interrupted. Container inventory unavailable.")
        status = "Engine unavailable · Stale inventory" if self.containers else "Engine unavailable"
        show_error(self.banner, f"{status}: {detail}")
        self.banner.setText(self.banner.text() + "\nCheck the connection in Settings and refresh the inventory.")
        self.banner.show()
        self._invalidate_stats()
        self._prune_alerts(set())
        self.containers = self._without_stats()
        self._update_findings()
        self.inventory.set_read_only(True)
        if self.resource_table.selectionModel().hasSelection():
            self._resource_selection()
        self.model_filter(refresh_inspector=True)
        self.engine_status.setText("Stale inventory" if self.containers else status)
        self.engine_status.setToolTip(status)
        self.quick_popup.refresh_rows()
        self._activity("Engine unavailable", detail)

    def _containers_received(self, result, _legacy=None):
        self.list_command = None
        if isinstance(result, list):
            self._apply_container_rows(result)
            return
        if result.state != "ok":
            self._inventory_failed(result.stderr.decode(errors="replace").strip() or f"Engine command {result.state}.")
            return
        try:
            rows = parse_containers(result.stdout, engine=self.engine().name)
        except (ValueError, RecursionError):
            self._inventory_failed("Invalid or incomplete container inventory.")
            return
        self.banner.hide()
        self.engine_status.setText("Connected")
        self.engine_status.setToolTip("")
        previous = {r["ID"]: r for r in self.containers}
        for row in rows:
            old = previous.get(row["ID"], {})
            if row["State"] == old.get("State") == "running":
                row.update({key: old[key] for key in ("CPU", "Memory") if key in old})
        self._apply_container_rows(rows)
        self._check_stats()

    def _apply_container_rows(self, rows, *, loaded=True):
        recovering = loaded and not self.inventory_loaded and self.current_container is not None
        self.inventory_loaded = loaded
        self.inventory.set_read_only(bool(self._inventory_block()))
        current = {item.get("ID"): item for item in rows}
        running = {key for key, item in current.items() if item.get("State") == "running"}
        if running != {key for key, state in self.previous_states.items() if state == "running"}:
            self._invalidate_stats()
        alerts = truth(self.settings.value("alerts_enabled", True))
        self._prune_alerts(running if alerts else set())
        if self.previous_states:
            for identifier, item in current.items():
                old_state = self.previous_states.get(identifier)
                state = item.get("State", "")
                unhealthy = inventory_state(item)[1] == "unhealthy"
                if old_state and old_state != state and state in {"exited", "dead", "restarting"}:
                    if alerts:
                        self._notify("Container state changed", f"{item.get('Names', identifier)} is {state}.")
                    self._activity("Container state changed", f"{item.get('Names', identifier)} · {old_state} → {state}", identifier)
                if unhealthy and self.previous_health.get(identifier) is not True:
                    if alerts:
                        self._notify("Container health check failed", f"{item.get('Names', identifier)} is unhealthy.")
                    self._activity("Container unhealthy", item.get("Names", identifier), identifier)
        self.previous_states = {identifier: item.get("State", "") for identifier, item in current.items()}
        self.previous_health = {identifier: inventory_state(item)[1] == "unhealthy" for identifier, item in current.items()}
        self.containers = self._decorate_rows(rows)
        if self.pages.currentIndex() == PAGES.index("Doctor"):
            self._update_findings()
        elif self.pages.currentIndex() == PAGES.index("Activity"):
            self._update_activity_status()
        if self.resource_table.selectionModel().hasSelection():
            self._resource_selection()
        self.model_filter(refresh_inspector=recovering)
        self.quick_popup.refresh_rows()

    def _poll_interval(self):
        interval = bounded_setting(self.settings, "poll_seconds")
        if not self.isVisible() and truth(self.settings.value("keep_running", False)):
            return max(30, interval)
        return interval

    def apply_preferences(self, theme_override=None):
        theme.apply(QApplication.instance(), theme_override or str(self.settings.value("theme", "system")))
        self._apply_controls()

    def _apply_controls(self):
        engine = self.engine()
        self.engine_name.setText(engine.name.title())
        self.connection_name.set_name(connection_label(engine))
        mode = str(self.settings.value("view_mode", "list"))
        self.modes[next((i for i, value in enumerate(VIEW_MODES.values()) if value == mode), 0)].setChecked(True)
        level = detail_level(self.settings)
        self.details[level].setChecked(True)
        self._set_detail(level)
        if not truth(self.settings.value("alerts_enabled", True)):
            self._prune_alerts(set())
        self.lock_label.setVisible(truth(self.settings.value("read_only", False)))
        self._layout_footer()
        blocked = self._mutation_block()
        self.inventory.set_read_only(bool(self._inventory_block()))
        self.deploy_hint.setText(blocked or "Review a Compose file before starting a service.")
        self._set_deploy_phase(self.deploy_phase)
        self._update_preview()
        self._refresh_service_icons()
        self.poll_timer.start(self._poll_interval() * 1000)
        try:
            self._write_autostart(truth(self.settings.value("autostart", False)))
        except OSError as error:
            self._activity("Autostart update failed", str(error))
            self.statusBar().showMessage(f"Could not update autostart: {error}", 10000)

    def showEvent(self, event):
        super().showEvent(event)
        self.poll_timer.start(self._poll_interval() * 1000)

    def open_settings(self):
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        try:
            values["connection"] = validate_connection(values["connection"])
        except ValueError as error:
            QMessageBox.warning(self, "Invalid connection", str(error))
            return
        previous = self.engine()
        if self.connection_blocked:
            self.connection_blocked = False
            self.pages.widget(PAGES.index("Deploy")).setEnabled(True)
            self.pages.widget(PAGES.index("Doctor")).setEnabled(True)
        for key, value in values.items():
            self.settings.setValue(key, value)
        self.settings.sync()
        if previous != self.engine():
            self.connection_generation += 1
            self.list_command = self.stats_command = None
            self.active_mutations.clear()
            self._set_deploy_phase(None)
            self._apply_container_rows([], loaded=False)
            self._clear_resources()
            self.compose_file.clear()
            self.compose_service_input.clear()
            self.compose_status.setText("Engine commands are disabled in simulation." if self.simulate is not None else "")
            self.diagnosis_pending = False
            self.doctor_text.clear()
            self._update_findings()
            self.export_button.set_availability(False, "Run checks or diagnose a container first.")
            self.banner.hide()
            self.engine_status.setToolTip("")
            self.engine_status.setText("Simulation" if self.simulate is not None else "Connecting…")
            self.quick_popup.refresh_rows()
            if self.pages.currentIndex() == PAGES.index("Resources"):
                self.refresh_resources()
        self.apply_preferences()
        self._activity("Settings changed", "Engine, monitoring, or appearance preferences were updated.")
        self.refresh_containers()

    def _write_autostart(self, enabled):
        config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        desktop_file = config_home / "autostart" / f"{DESKTOP_ID}.desktop"
        if enabled:
            desktop_file.parent.mkdir(parents=True, exist_ok=True)
            desktop_file.write_text(
                desktop_entry() + "X-GNOME-Autostart-enabled=true\n",
                encoding="utf-8",
            )
        elif desktop_file.exists():
            desktop_file.unlink()

    def _prune_alerts(self, identifiers):
        for key in list(self.alert_started):
            if key[0] not in identifiers:
                del self.alert_started[key]
                self.alert_sent.discard(key)

    def _without_stats(self):
        return [{k: v for k, v in item.items() if k not in ("CPU", "Memory")} for item in self.containers]

    def _invalidate_stats(self):
        self.stats_generation += 1
        command, self.stats_command = self.stats_command, None
        if command is not None and command.state == "running":
            command.cancel()

    def _check_stats(self):
        if self.stats_command is not None or self.simulate is not None or not any(r["State"] == "running" for r in self.containers):
            return
        engine = self.engine()
        generation = self.stats_generation
        argv = engine.argv(["stats", "--no-stream", "--format", "{{.ID}}|{{.Name}}|{{.CPUPerc}}|{{.MemPerc}}"])
        self.stats_command = self._run(argv, self._stats_received, timeout_ms=12000,
                                       current=lambda: generation == self.stats_generation)

    def _stats_received(self, result):
        self.stats_command = None
        enabled = truth(self.settings.value("alerts_enabled", True))
        cpu_limit = bounded_setting(self.settings, "alert_cpu")
        mem_limit = bounded_setting(self.settings, "alert_memory")
        hold = bounded_setting(self.settings, "alert_seconds")
        now = time.monotonic()
        rows = self._without_stats()
        running = {r["ID"]: r for r in rows if r.get("State") == "running"}
        prefixes = {}
        seen = set()
        output = result.stdout if result.state == "ok" else b""
        for line in output.decode(errors="replace").splitlines():
            fields = line.split("|")
            if len(fields) != 4:
                continue
            short_id, _name, cpu, memory = fields
            if not short_id:
                continue
            record = running.get(short_id)
            if record is None:
                length = len(short_id)
                if length not in prefixes:
                    matches = {}
                    for identifier, candidate in running.items():
                        prefix = identifier[:length]
                        matches[prefix] = candidate if prefix not in matches else None
                    prefixes[length] = matches
                record = prefixes[length].get(short_id)
            if not record:
                continue
            identifier = record["ID"]
            for metric, raw, limit in (("CPU", cpu, cpu_limit), ("Memory", memory, mem_limit)):
                try:
                    value = float(raw.strip().removesuffix("%"))
                except ValueError:
                    continue
                if not 0 <= value < 1e9:
                    continue
                record[metric] = value
                if not enabled:
                    continue
                key = (identifier, metric)
                seen.add(key)
                if limit > 0 and value >= limit:
                    started = self.alert_started.setdefault(key, now)
                    if hold == 0 or now - started >= hold:
                        if key not in self.alert_sent:
                            self._notify(f"High {metric} usage", f"{record['Names']} has {value:.1f}% {metric} usage.")
                            self.alert_sent.add(key)
                else:
                    self.alert_started.pop(key, None)
                    self.alert_sent.discard(key)

        for key in self.alert_started.keys() - seen:
            del self.alert_started[key]
            self.alert_sent.discard(key)
        if rows != self.containers:
            self.containers = rows
            self.model_filter()

    def _build_tray(self):
        tray = QSystemTrayIcon(self.windowIcon(), self)
        tray.setToolTip("Dockmoid")
        menu = QMenu(self)
        for title, symbol, callback in (("Show manager", "layout-dashboard", self.show_window),
                                        ("Quick status", "activity", self.show_quick_popup),
                                        ("Refresh containers", "refresh-cw", self.refresh_containers),
                                        ("Settings", "sliders-horizontal", self.open_settings),
                                        ("Quit Dockmoid", "log-out", self.quit)):
            if title in ("Settings", "Quit Dockmoid"):
                menu.addSeparator()
            action = menu.addAction(title, callback)
            self.symbols[action] = symbol
        tray.setContextMenu(menu)
        tray.activated.connect(self._tray_activated)
        return tray

    def _tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_quick_popup()

    def check_tray(self):
        available = QSystemTrayIcon.isSystemTrayAvailable()
        was_visible = self.tray.isVisible()
        if available != was_visible:
            self.tray.setVisible(available)
            self._activity("System tray changed", "Tray is available." if available else "Tray is unavailable; the manager remains accessible as a normal window.")
        if not available and not self.isVisible() and not self._quitting:
            self.show_window()

    def show_quick_popup(self):
        point = QCursor.pos()
        screen = QApplication.screenAt(point) or QApplication.primaryScreen()
        if screen:
            self.quick_popup.available_area = screen.availableGeometry()
        self.quick_popup.refresh_rows()
        self.quick_popup.fit_screen(point)
        self.quick_popup.show()

    def show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        if self._quitting:
            event.accept()
        elif truth(self.settings.value("keep_running", False)) and self.tray.isVisible():
            event.ignore()
            self.hide()
            self.poll_timer.start(self._poll_interval() * 1000)
            self.statusBar().showMessage("Dockmoid is running in the system tray.")
        else:
            event.ignore()
            self.quit()

    def quit(self):
        if self._quitting:
            return
        self._quitting = True
        self.poll_timer.stop()
        self.tray_timer.stop()
        self.runner.shutdown()
        self.tray.hide()
        QApplication.instance().quit()

    def _notify(self, title, body):
        if not truth(self.settings.value("alerts_enabled", True)):
            return
        if self.tray.isVisible():
            self.tray.showMessage(title, body, QSystemTrayIcon.MessageIcon.Information, 5000)
        elif self.isVisible():
            self.statusBar().showMessage(f"{title}: {body}", 8000)

    def _clear_activity(self):
        self.activity_items.clear()
        self.activity.clear()
        self.activity.hide()
        self.activity_empty.show()
        self.clear_activity.setEnabled(False)
        self._update_activity_status()

    def _open_activity(self, item):
        target = item.data(Qt.ItemDataRole.UserRole)
        if not target:
            return
        generation, identifier = target
        if generation != self.connection_generation:
            self.statusBar().showMessage("This event belongs to an earlier connection.", 5000)
            return
        self.open_container(identifier)

    @staticmethod
    def _activity_icon(item, palette):
        if item.data(Qt.ItemDataRole.UserRole):
            item.setIcon(glyph("arrow-up-right", palette.link().color()))
        else:
            item.setIcon(glyph("clock", palette.windowText().color()))

    def _activity(self, title, detail, identifier=None):
        line = f"{time.strftime('%H:%M:%S')}  {title}  ·  {detail}"
        self.activity_items.insert(0, line)
        self.activity_items = self.activity_items[:300]
        self.activity_empty.hide()
        self.activity.show()
        item = QListWidgetItem(line)
        self.activity.insertItem(0, item)
        self.clear_activity.setEnabled(True)
        item.setToolTip(escape(line))
        if identifier:
            item.setData(Qt.ItemDataRole.UserRole, (self.connection_generation, identifier))
            item.setToolTip("Open container · " + escape(line))
        self._activity_icon(item, self.palette())
        if self.activity.count() > 300:
            self.activity.takeItem(300)
        self._update_activity_status()

    def perform_action(self, action):
        if self._inventory_block():
            return
        record = self.selected_record()
        if not record:
            return
        identifier = record.get("ID", "")
        if action in {"update", "apply"}:
            self.apply_compose(update=action == "update")
            return
        available, reason = available_actions(record, busy=identifier in self.active_mutations).get(action, (False, "Unsupported action"))
        if not available:
            self.action_reason.setText(reason)
            return
        target_before_confirmation = self._selection_target()
        target = record.get("Names") or identifier
        title = "Resume" if action == "unpause" else action.title()
        answer = self._confirm_mutation(f"{title} container?",
                         f"{title} container {target}?\n\nID: {identifier}")
        if answer != QMessageBox.StandardButton.Yes or identifier in self.active_mutations:
            return
        if target_before_confirmation != self._selection_target():
            return
        try:
            argv = action_command(self.engine(), action, identifier)
        except ValueError as error:
            QMessageBox.warning(self, "Action refused", str(error))
            return
        self.active_mutations.add(identifier)
        self._update_action_state(self.current_container)
        self._run(argv, lambda result: self._action_finished(record, action, result), timeout_ms=120000)

    def _action_finished(self, record, action, result):
        identifier = record.get("ID", "")
        self.active_mutations.discard(identifier)
        if result.state == "ok":
            self._activity(f"{action.title()} completed", record.get("Names", identifier), identifier)
            self.statusBar().showMessage(f"{action.title()} completed for {record.get('Names', identifier)}.", 5000)
            self.refresh_containers()
        else:
            detail = result.stderr.decode(errors="replace").strip() or result.state
            QMessageBox.warning(self, f"{action.title()} failed", detail)
        if self.current_container and self.current_container["ID"] == identifier:
            self.refresh_inspector()

    def choose_compose(self):
        path, _filter = QFileDialog.getOpenFileName(self, "Select Compose file", str(Path.home()), "Compose files (*.yaml *.yml);;All files (*)")
        if path:
            self.compose_file.setText(str(Path(path).expanduser().resolve()))

    def deploy_compose(self):
        self.validate_compose(deploy=True)

    def validate_compose(self, *, deploy=False):
        if self.deploy_phase == VALIDATING or (deploy and (self.deploy_phase or self._mutation_block())):
            return
        path = self.compose_file.text().strip()
        service = self.compose_service_input.text().strip()
        if not path or not service:
            self.compose_status.setText("Choose a Compose file and enter one service name.")
            return
        try:
            command = compose_config_command(self.engine(), path, service)
        except ValueError as error:
            self.compose_status.setText(str(error))
            return
        if deploy:
            self._set_deploy_phase(VALIDATING)
        self._request_validation(command, lambda result: self._compose_validated(result, path, service, deploy))

    def _compose_validated(self, result, path, service, deploy):
        generation = self.connection_generation, self.compose_generation
        try:
            self._start_validated_service(result, path, service, deploy, generation)
        finally:
            if deploy and generation == (self.connection_generation, self.compose_generation) and self.deploy_phase == VALIDATING:
                self._set_deploy_phase(None)

    def _start_validated_service(self, result, path, service, deploy, generation):
        if deploy and self._mutation_block():
            self.compose_status.setText(self._mutation_block())
            return
        if result.state != "ok":
            self.compose_status.setText("Compose validation failed. Check the selected file, engine, and connection; configuration details are not shown.")
            self._activity("Compose validation failed", result.state)
            return
        if service.encode() not in result.stdout.splitlines():
            self.compose_status.setText(f"Service '{service}' was not found in the Compose file.")
            return
        if not deploy:
            self.compose_status.setText(f"Validation passed for service {service}. No containers were started.")
            return
        answer = self._confirm_mutation("Create and start service?",
                         f"Create and start service '{service}'?\n\nCompose file:\n{path}\n\nOnly this service will be started.")
        if generation != (self.connection_generation, self.compose_generation):
            return
        if answer != QMessageBox.StandardButton.Yes:
            self.compose_status.setText("Deployment cancelled. No service was started.")
            return
        self._set_deploy_phase(STARTING)
        self.compose_status.setText(self.deploy_phase)
        self._run(compose_up_command(self.engine(), path, service),
                  lambda done: self._deploy_finished(done, service, generation), timeout_ms=180000)

    def _deploy_finished(self, result, service, generation):
        self._set_deploy_phase(None)
        current = generation == (self.connection_generation, self.compose_generation)
        if result.state == "ok":
            if current:
                self.compose_status.setText(f"Compose service {service} was created/started.")
            self._activity("Compose deploy completed", service)
            self.refresh_containers()
        else:
            self._activity("Compose deploy failed", f"{service} · {result.state}")
            if current:
                self.compose_status.setText(f"Compose deployment failed ({result.state}). Review the engine connection and permissions.")

    def apply_compose(self, update=False):
        if self._inventory_block():
            return
        path = self.compose_path
        service = self.compose_service
        project = self.compose_project
        record = self.current_container
        target_before_confirmation = self._selection_target()
        if not record or not path or not service or not project:
            self.action_reason.setText("Inspect a Compose-managed container first.")
            return
        identifier = record["ID"]
        if identifier in self.active_mutations:
            return
        try:
            build = compose_update_command if update else compose_up_command
            command = build(self.engine(), path, service, project)
        except ValueError as error:
            self.action_reason.setText(str(error))
            return
        verb = "pull and update" if update else "apply Compose changes"
        detail = f"{verb.capitalize()}?\n\nProject: {project}\nService: {service}\nCompose file:\n{path}"
        answer = self._confirm_mutation(f"{verb.title()}?", detail)
        if answer != QMessageBox.StandardButton.Yes or identifier in self.active_mutations:
            return
        if target_before_confirmation != self._selection_target():
            return
        self.active_mutations.add(identifier)
        self._update_action_state(self.current_container)
        self._run(command, lambda result: self._action_finished(record, verb, result), timeout_ms=180000)

    def search_hub(self):
        query = self.hub_query.text().strip()
        self.hub_status.show()
        self.hub_status.setToolTip("")
        self.hub_status.setAccessibleDescription("")
        if self.simulate is not None:
            self._sample_images(query)
            return
        if not self.hub_search_button.isEnabled():
            return
        if not query:
            self.hub_status.setText("Enter an image or repository name to search.")
            return
        self.hub_search_button.setEnabled(False)
        self.hub_cards.setEnabled(False)
        self.hub_query.setReadOnly(True)
        self.hub_status.setText("Searching Docker Hub…")
        task = SearchTask(query)
        task.signals.finished.connect(self._hub_results)
        self._search_task = task
        QThreadPool.globalInstance().start(task)

    def _hub_results(self, response):
        self.hub_search_button.setEnabled(True)
        records, error = response
        self.hub_query.setReadOnly(False)
        self.hub_cards.setEnabled(True)
        self.hub_cards.set_results(records)
        self.hub_status.setVisible(bool(error) or not records)
        if error:
            show_error(self.hub_status, error)
        else:
            self.hub_status.setToolTip("")
            self.hub_status.setAccessibleDescription("")
            self.hub_status.setText("" if records else "No results. Try another repository or image name.")

    def _switch_resource_kind(self):
        self.refresh_resources(reset_search=True)

    def _clear_resources(self, *, reset_search=True):
        self.resource_generation += 1
        self.resource_remove.set_availability(False, "Select a resource to review removal.")
        self.resource_records = []
        self._resource_columns(RESOURCE_KINDS[self.resource_kind.tabText(self.resource_kind.currentIndex())])
        if reset_search:
            self.resource_search.clear()
        self.resource_search.setEnabled(False)
        self.resource_details.clear()
        self.resource_details.hide()
        self.resource_model.set_records([])
        self.resource_status.clear()
        self.resource_status.setToolTip("")
        self.resource_status.setAccessibleDescription("")

    def refresh_resources(self, *_args, reset_search=False):
        self._clear_resources(reset_search=reset_search)
        if self.connection_blocked:
            self.resource_status.setText("Replace the invalid connection in Settings.")
            return
        generation = self.resource_generation
        title = self.resource_kind.tabText(self.resource_kind.currentIndex())
        self.resource_search.setPlaceholderText(f"Search {title.lower()}…")
        resource = RESOURCE_KINDS[title]
        if self.simulate is not None:
            field = {"image": "Image", "volume": "Mounts", "network": "Networks"}[resource]
            names = sorted({r[field] for r in self.containers if r.get(field)})
            records = [{"Name": name, "ID": f"sample-{i}", "Details": "Simulation"} for i, name in enumerate(names)]
            self._set_resources(records, resource)
            return
        self.resource_status.setText(f"Loading {title.lower()}…")
        self._run(resource_list_command(self.engine(), resource), lambda result: self._resources_received(result, resource),
                  timeout_ms=20000, current=lambda: generation == self.resource_generation)

    def _resources_received(self, result, resource):
        if result.state != "ok":
            detail = result.stderr.decode(errors="replace").strip() or result.state
            show_error(self.resource_status, f"Could not read {resource} inventory: {detail}")
            return
        try:
            source = parse_records(result.stdout, require_array=self.engine().name == "podman")
            for raw in source:
                target = raw.get("ID", raw.get("Id", raw.get("Name")))
                if not isinstance(target, str) or not target.strip():
                    raise ValueError("Missing resource identifier")
                if resource != "image" and (not isinstance(raw.get("Name"), str) or not raw["Name"].strip()):
                    raise ValueError("Missing resource name")
        except (ValueError, RecursionError):
            self._clear_resources(reset_search=False)
            show_error(self.resource_status, f"Invalid or incomplete {resource} inventory. Refresh to try again.")
            return
        records = []
        for raw in source:
            identifier = str(raw.get("ID", raw.get("Id", raw.get("Name", ""))))
            if resource == "image":
                if isinstance(raw.get("Names"), list) and raw["Names"]:
                    for alias in raw["Names"]:
                        if isinstance(alias, str) and alias:
                            records.append({"Name": alias, "ID": identifier, "Details": str(raw.get("Size", "")), "Target": alias})
                    continue
                name = str(raw.get("Repository") or raw.get("Names") or raw.get("Name") or "")
                tag = str(raw.get("Tag", ""))
                if tag and tag != "<none>":
                    name = f"{name}:{tag}"
                details = str(raw.get("Size", ""))
            elif resource == "volume":
                name = str(raw.get("Name", identifier))
                details = str(raw.get("Driver", ""))
            else:
                name = str(raw.get("Name", identifier))
                details = " · ".join(str(raw.get(key, "")) for key in ("Driver", "Scope") if raw.get(key))
            row = {"Name": name, "ID": identifier, "Details": details}
            if resource == "image" and raw.get("Repository") not in (None, "", "<none>") and raw.get("Tag") not in (None, "", "<none>"):
                row["Target"] = name
            records.append(row)
        self._set_resources(records, resource)

    def _resource_columns(self, resource):
        self.resource_table.weights = (75, 25) if resource == "volume" else (46, 34, 20)
        self.resource_model.set_resource_kind(resource)

    def _set_resources(self, records, resource):
        self._resource_columns(resource)
        self.resource_records = records
        self.resource_search.setEnabled(bool(records))
        self._filter_resources()
        if not records:
            message = f"No {resource}s in simulation." if self.simulate is not None else f"No {resource}s found. Refresh to check again."
            self.resource_status.setText(message)

    def _filter_resources(self):
        query = self.resource_search.text().strip().casefold()
        rows = [row for row in self.resource_records if any(query in value.casefold() for value in row.values())]
        self.resource_model.set_records(rows)
        self._resource_selection()

    def _related_containers(self, kind, record):
        if kind != "image":
            return self.containers
        name, identifier = record["Name"], record["ID"]
        aliases = {image_reference(r["Name"]) for r in self.resource_records if identifier and r["ID"] == identifier}
        aliases.add(image_reference(name))
        return [dict(r, Image=name) if r.get("Image") and image_reference(r["Image"]) in aliases else r
                for r in self.containers]

    def _resource_block(self, kind, record):
        if blocked := self._mutation_block():
            return blocked
        if not record:
            return "Select a resource to review removal."
        name, identifier = record["Name"], record["ID"]
        if kind == "network" and name.casefold() in {"bridge", "none", "host", "podman", "ingress", "docker_gwbridge"}:
            return "Built-in networks cannot be removed."
        if not self.inventory_loaded or not self.banner.isHidden():
            return "Refresh the container inventory before removing resources."
        field = {"image": "Image", "volume": "Mounts", "network": "Networks"}[kind]
        if any(field not in row or (field == "Image" and not row[field].strip()) for row in self.containers):
            return "Container references are incomplete. Removal is disabled."
        if any(_references(kind, name, identifier, container) for container in self._related_containers(kind, record)):
            return "In use by a container. Removal is disabled."
        return ""

    def _resource_selection(self):
        rows = self.resource_table.selectionModel().selectedRows()
        record = self.resource_model.records[rows[0].row()] if rows else None
        title = self.resource_kind.tabText(self.resource_kind.currentIndex())
        kind = RESOURCE_KINDS[title]
        if record and self.inventory_loaded:
            self.resource_details.set_record(kind, record, self._related_containers(kind, record))
        else:
            self.resource_details.clear()
        self.resource_details.setVisible(bool(record) and self.inventory_loaded)
        blocked = self._resource_block(kind, record)
        self.resource_remove.set_availability(not blocked, blocked)
        count = len(self.resource_model.records)
        hint = blocked or ("Removing a volume permanently deletes its data." if kind == "volume" else "")
        if not count and self.resource_records:
            hint = "No matches. Clear the search or try another term."
        self.resource_status.setText(f"{count} shown   ·   {hint}" if hint else f"{count} shown")

    def remove_resource(self):
        rows = self.resource_table.selectionModel().selectedRows()
        if not rows:
            return
        record = self.resource_model.records[rows[0].row()]
        resource = RESOURCE_KINDS[self.resource_kind.tabText(self.resource_kind.currentIndex())]
        if self._resource_block(resource, record):
            return
        target = record.get("Target") or record.get("ID") or record.get("Name")
        preview = f"Resource: {resource}\nTarget: {target}\n\nThis removes the selected resource from the chosen engine."
        if resource == "volume":
            preview += "\n\nAll data in this volume will be permanently deleted. This cannot be undone."
        generation = self.resource_generation, self.inventory_epoch
        answer = self._confirm_mutation(f"Remove {resource}?", preview)
        if answer != QMessageBox.StandardButton.Yes or generation != (self.resource_generation, self.inventory_epoch):
            return
        selected = self.resource_table.selectionModel().selectedRows()
        if not selected or self.resource_model.records[selected[0].row()] is not record or self._resource_block(resource, record):
            return
        try:
            command = resource_commands(self.engine(), resource, target)
        except ValueError as error:
            QMessageBox.warning(self, "Removal refused", str(error))
            return
        self._run(command, lambda result: self._resource_removed(result, target), timeout_ms=120000)

    def _resource_removed(self, result, target):
        if result.state == "ok":
            self._activity("Resource removed", str(target))
            self.refresh_resources()
        else:
            QMessageBox.warning(self, "Removal failed", result.stderr.decode(errors="replace").strip() or result.state)

    def _report_changed(self):
        self.doctor_text.setVisible(not self.doctor_text.document().isEmpty())

    def _show_report(self, report):
        self.doctor_hint.setText("Diagnostic report ready for export.")
        self.doctor_text.setPlainText(redact_report(report))
        self.export_button.set_availability(True)

    def _doctor_request(self, args, callback):
        self.doctor_hint.setText("Collecting diagnostic report…")
        self.export_button.set_availability(False, "Waiting for the diagnostic report.")
        self.doctor_generation += 1
        generation = self.doctor_generation
        self._run(self.engine().argv(args), callback, timeout_ms=20000,
                  current=lambda: generation == self.doctor_generation)

    def diagnose_selected(self):
        if not self.inventory_loaded:
            return
        record = self.selected_record()
        if not record:
            self.statusBar().showMessage("Select a container first.")
            return
        self._diagnose_container(record["ID"])

    def _diagnose_container(self, identifier):
        if self._quitting or self.connection_blocked or not self.inventory_loaded or self.simulate is not None:
            return
        record = next((row for row in self.containers if row["ID"] == identifier), None)
        if not record or not identifier:
            return
        if self.pages.currentIndex() != PAGES.index("Doctor"):
            self.show_page("Doctor")
        self.diagnosis_pending = True
        self.doctor_text.setPlainText("Collecting container diagnosis…")
        self._doctor_request(["inspect", identifier], lambda result: self._diagnose_inspect(result, record))

    def _diagnose_inspect(self, result, record):
        inspect_data = self._decode_inspection(result)
        self._doctor_request(["logs", "--timestamps", "--tail", "250", record["ID"]],
                             lambda logs: self._diagnose_logs(logs, record, inspect_data))

    def _diagnose_logs(self, result, record, inspect_data):
        self.diagnosis_pending = False
        logs = self._log_text(result) if result.state == "ok" else ""
        findings = diagnose(record, inspect_data, logs)
        if not logs.strip():
            reason = "logs unavailable" if result.state != "ok" else "no recent log lines returned"
            findings.insert(0, f"Diagnosis incomplete. Container {reason}.")
        report = "Dockmoid diagnostic report\n" + "=" * 28 + "\n"
        report += f"Generated: {time.strftime('%Y-%m-%d %H:%M:%S %Z')}\n"
        report += f"Engine: {self.engine().name}\nConnection: {self.engine().connection or self.engine().context or 'default'}\n"
        report += f"Container: {record.get('Names', '')}\nState: {record.get('State', '')}\n"
        report += "\nFindings\n" + "\n".join(f"- {finding}" for finding in findings)
        self._show_report(report)
        self._activity("Container diagnosis completed", record.get("Names", ""), record.get("ID"))

    def run_doctor(self):
        self.diagnosis_pending = False
        self.doctor_text.setPlainText("Checking engine connectivity and current inventory…")
        self._doctor_request(["version", "--format", "{{.Server.Version}}"], self._doctor_engine)

    def _doctor_engine(self, result):
        if result.state != "ok":
            report = f"Engine check failed ({result.state}).\n{result.stderr.decode(errors='replace')}"
            self._show_report(report)
            return
        version = result.stdout.decode(errors="replace").strip()
        engine = self.engine()
        count = len(self.containers) if self.inventory_loaded else "unavailable"
        self._show_report(f"Engine: {engine.name}\nServer version: {version}\n"
                          f"Connection: {engine.connection or engine.context or 'default'}\n"
                          f"Containers: {count}\n\nNo destructive checks were run.")

    def export_report(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Export redacted problem report", str(Path.home() / "dockmoid-report.txt"), "Text files (*.txt)")
        if not path:
            return
        content = redact_report(self.doctor_text.toPlainText())
        try:
            Path(path).write_text(content, encoding="utf-8")
        except OSError as error:
            QMessageBox.warning(self, "Export failed", str(error))
            return
        self.statusBar().showMessage(f"Redacted report saved to {path}.", 5000)
