"""Native controls adapted from QuickView (GPLv3), preview/action_ui.py,
preview/views.py, media/inspector.py and desktop/theme.py, for Dockmoid.
"""

from bisect import bisect_left
from functools import cache, partial
from html import escape
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QSize, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QStyle,
    QSizePolicy,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from . import artwork, icon_sources, service_icons
from .components import ActionButton, Card
from .theme import GAP, PAGE, ROW, SECTION, TIGHT

_ACTIONS = {
    "start": ("play", "Start the selected container."),
    "stop": ("square", "Stop the selected container."),
    "restart": ("rotate-cw", "Restart the selected container."),
    "pause": ("pause", "Suspend container processes."),
    "resume": ("play", "Resume paused container processes."),
    "update": ("download", "Update the service from its image."),
    "apply compose": ("layers", "Apply the Compose configuration."),
    "diagnose container": ("stethoscope", "Check the container for problems."),
    "overview": ("layout-dashboard", "Show container details and resource use."),
    "logs": ("logs", "Show container log output."),
    "health": ("heart-pulse", "Show health check results."),
    "events": ("activity", "Show recent container events."),
    "refresh inspector": ("refresh-cw", "Reload the selected container details."),
    "copy": ("clipboard-copy", "Choose a container detail to copy."),
    "customize service icon": ("palette", "Change the icon for this service."),
    "choose icon": ("image-plus", "Choose a library icon or local image."),
    "use automatic icon": ("undo-2", "Restore automatic service icon matching."),
}
for _field in ("name", "ID", "image", "project", "service", "ports"):
    _ACTIONS[f"copy {_field.lower()}"] = (
        "copy",
        f"Copy the {_field} to the clipboard.",
    )

_ALIASES = {
    "unpause": "resume",
    "apply": "apply compose",
    "diagnose": "diagnose container",
    "refresh": "refresh inspector",
}


def _key(text: str) -> str:
    text = text.partition("\t")[0].replace("&", "").strip().rstrip(".…").casefold()
    text = text.replace("_", " ").replace("-", " ")
    return _ALIASES.get(text, text)


def decorate(menu: QMenu) -> None:
    menu.setToolTipsVisible(True)
    if not menu.styleSheet():
        menu.setStyleSheet(
            f"QMenu::item {{ padding: {TIGHT}px {SECTION + GAP}px {TIGHT}px {GAP}px; }}"
            f"QMenu::icon {{ left: {TIGHT}px; }}"
            f"QMenu::separator {{ margin: {TIGHT}px {GAP}px; }}"
        )
    for action in menu.actions():
        if action.isSeparator():
            continue
        if action.menu() is not None:
            decorate(action.menu())
        data = action.data()
        label = _key(action.text())
        spec = _ACTIONS.get(label)
        if not spec and isinstance(data, str):
            spec = _ACTIONS.get(_key(data))
        if not spec and _key(menu.title()) == "copy":
            spec = _ACTIONS.get(f"copy {label}")
        if not spec:
            continue
        symbol, hint = spec
        palette = menu.palette()
        style = f"{symbol}:{palette.cacheKey()}"
        existing = action.icon()
        owned = action.property("_dockmoidIconKey") == existing.cacheKey()
        if existing.isNull() or (
            owned and action.property("_dockmoidIconStyle") != style
        ):
            link = palette.link().color()
            icon = artwork.glyph(symbol, link)
            foreground = (
                palette.window().color()
                if link.lightness() > 128
                else palette.highlightedText().color()
            )
            active = artwork.glyph(symbol, foreground)
            for size in active.availableSizes():
                icon.addPixmap(active.pixmap(size), QIcon.Mode.Active)
            action.setIcon(icon)
            action.setIconVisibleInMenu(True)
            action.setProperty("_dockmoidIconKey", icon.cacheKey())
            action.setProperty("_dockmoidIconStyle", style)
        if not action.toolTip() or action.toolTip() == action.iconText():
            action.setToolTip(action.statusTip() or hint)


_BACKING = QColor("#e3e7ed")


def _needs_backing(pixmap, background):
    if pixmap.isNull() or background.lightness() >= 128:
        return False
    average = (
        pixmap.scaled(
            1,
            1,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        .toImage()
        .pixelColor(0, 0)
    )
    return average.alpha() > 0 and average.lightness() < 100


class _Library(QListWidget):
    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Home and not self.selectedItems():
            for row in range(self.count()):
                if not self.isRowHidden(row):
                    self.setCurrentRow(row)
                    return
        super().keyPressEvent(event)


class _LogoDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(0, max(36, option.fontMetrics.height()) + GAP)

    @staticmethod
    def _badge(option, index):
        icon = index.data(Qt.ItemDataRole.UserRole)
        source = icon.source if icon else "Bundled"
        metrics = option.fontMetrics
        rect = option.rect.adjusted(GAP, 0, -GAP, 0)
        width = min(rect.width() // 2, metrics.horizontalAdvance(source) + 2 * GAP)
        rect.setLeft(rect.right() - width + 1)
        rect.setHeight(metrics.height() + TIGHT)
        rect.moveTop(option.rect.y() + (option.rect.height() - rect.height()) // 2)
        return rect, metrics.elidedText(source, Qt.TextElideMode.ElideRight, width - GAP)

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        rect, source = self._badge(option, index)
        palette = option.palette
        selected = option.state & QStyle.StateFlag.State_Selected
        color = palette.highlightedText() if selected else palette.text()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill = color.color()
        fill.setAlpha(24)
        painter.setBrush(fill)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, TIGHT, TIGHT)
        painter.setPen(color.color())
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, source)
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setPen(color.color() if selected else palette.link().color())
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(option.rect.adjusted(1, 1, -2, -2))
        painter.restore()

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        icon = index.data(Qt.ItemDataRole.UserRole)
        name = (_display_text(icon.name) or "Unnamed icon") if icon else option.text
        badge, _ = self._badge(option, index)
        available = badge.left() - option.rect.left() - 36 - 4 * GAP
        option.text = option.fontMetrics.elidedText(
            name, Qt.TextElideMode.ElideRight, max(0, available)
        )
        if option.icon.isNull():
            return
        ratio = option.widget.devicePixelRatioF() if option.widget else 1.0
        logo = option.icon.pixmap(QSize(28, 28), ratio)
        tile = QPixmap(round(36 * ratio), round(36 * ratio))
        tile.setDevicePixelRatio(ratio)
        tile.fill(Qt.GlobalColor.transparent)
        with QPainter(tile) as painter:
            if _needs_backing(logo, option.palette.base().color()):
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(_BACKING)
                painter.drawRoundedRect(0, 0, 36, 36, 7, 7)
            size = logo.deviceIndependentSize()
            painter.drawPixmap(
                round((36 - size.width()) / 2), round((36 - size.height()) / 2), logo
            )
        option.decorationSize = QSize(36, 36)
        option.icon = QIcon(tile)
        option.icon.addPixmap(tile, QIcon.Mode.Selected)


class _Preview(QLabel):
    def paintEvent(self, event):
        if _needs_backing(self.pixmap(), self.palette().window().color()):
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(_BACKING)
                painter.drawRoundedRect(self.rect(), 10, 10)
        super().paintEvent(event)


def _display_text(value: str, limit: int = 144) -> str:
    text = " ".join(value.split())
    text = "".join(char for char in text if char.isprintable())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class _Caption(QLabel):
    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def describe(self, caption):
        self.setAccessibleName(caption)
        self.setToolTip("<qt>" + escape(caption).replace("\n", "<br>") + "</qt>")
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        metrics = self.fontMetrics()
        lines = self.accessibleName().split("\n")
        self.setText(
            "\n".join(
                metrics.elidedText(line, Qt.TextElideMode.ElideRight, self.width())
                for line in lines
            )
        )


def _fetch_preview(icon: icon_sources.Icon) -> service_icons.PreparedIcon:
    return service_icons.PreparedIcon(icon, icon_sources.fetch_icon(icon))


@cache
def catalogue_pool() -> QThreadPool:
    pool = QThreadPool(QApplication.instance())
    pool.setMaxThreadCount(4)
    return pool


@cache
def preview_pool() -> QThreadPool:
    pool = QThreadPool(QApplication.instance())
    pool.setMaxThreadCount(2)
    return pool


class _Pending:
    def __init__(self):
        self.search = Event()
        self.preview = Event()

    def cancel(self):
        self.search.set()
        self.preview.set()


class _Request(QObject):
    completed = Signal(object, object, object)

    def __init__(self, token, key, work, receive):
        super().__init__()
        self.token = token
        self.key = key
        self.work = work
        self.completed.connect(receive, Qt.ConnectionType.QueuedConnection)

    def run(self):
        if self.token.is_set():
            return
        try:
            result = self.work()
        except Exception:
            result = None
        if not self.token.is_set():
            self.completed.emit(self.token, self.key, result)


def _action(text, name, symbol, hint, color):
    button = ActionButton(text)
    button.setObjectName(name)
    button.setIcon(artwork.glyph(symbol, color))
    button.setIconSize(QSize(SECTION, SECTION))
    button.setToolTip(hint)
    button.setAccessibleDescription(hint)
    return button


class IconPicker(QDialog):
    def __init__(
        self, parent: QWidget | None, current_icon: QIcon, *, has_custom=False
    ):
        super().__init__(parent)
        self.setWindowTitle("Choose Service Icon")
        self.resize(600, 420)
        self._jobs = _Pending()
        self.destroyed.connect(self._jobs.cancel)
        self.remove_requested = False
        self._current = current_icon.pixmap(64, 64).toImage()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(PAGE, PAGE, PAGE, PAGE)
        layout.setSpacing(GAP)
        layout.setSizeConstraint(QBoxLayout.SizeConstraint.SetNoConstraint)
        self.setMinimumSize(360, 360)
        color = self.palette().link().color()
        self._detail = Card(self)
        self._summary = QHBoxLayout(self._detail)
        self._summary.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self._summary.setContentsMargins(TIGHT, TIGHT, TIGHT, TIGHT)
        self._summary.setSpacing(PAGE)
        self._preview = _Preview(objectName="iconPreview")
        self._preview.setFixedSize(72, 72)
        self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._summary.addWidget(self._preview, 0, Qt.AlignmentFlag.AlignCenter)
        self._details = QHBoxLayout()
        self._details.setSpacing(GAP)
        self._summary.addLayout(self._details, 1)
        labels = QVBoxLayout()
        labels.setSpacing(TIGHT)
        labels.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self._details.addLayout(labels, 1)
        self._caption = _Caption()
        self._caption.setObjectName("sectionTitle")
        self._metadata = _Caption()
        self._metadata.setObjectName("caption")
        labels.addWidget(self._caption)
        labels.addWidget(self._metadata)
        self._retry = _action(
            "Retry", "retryPreview", "refresh-cw", "Retry loading the selected icon.", color
        )
        self._retry.setAccessibleName("Retry preview")
        self._retry.clicked.connect(self._select)
        self._mode = QComboBox(objectName="iconColors")
        self._mode.setAccessibleName("Icon colors")
        self._mode.setToolTip(
            "Keep the original colors or tint with the window text color."
        )
        self._mode.addItems(["Original colors", "Tinted"])
        self._mode.currentIndexChanged.connect(self._render)
        options = QHBoxLayout()
        options.setSpacing(GAP)
        self._details.addLayout(options)
        self._mode.setMinimumHeight(ROW)
        self._mode.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        options.addWidget(self._mode, 1)
        options.addWidget(self._retry)

        browse = _action(
            "Browse…", "browseIcon", "folder-open", "Open a PNG, WebP or SVG file.", color
        )
        browse.setAccessibleName("Browse for a local icon")
        browse.clicked.connect(self._browse)

        toolbar = QWidget(self)
        self._filters = QHBoxLayout(toolbar)
        self._filters.setContentsMargins(0, 0, 0, 0)
        self._filters.setSpacing(GAP)
        layout.addWidget(toolbar)
        query = QHBoxLayout()
        query.setSpacing(GAP)
        self._filters.addLayout(query, 1)
        self._query = QLineEdit(placeholderText="Search service icons")
        self._query.setAccessibleName(self._query.placeholderText())
        self._query.setClearButtonEnabled(True)
        self._query.setMinimumHeight(ROW)
        QShortcut(QKeySequence.StandardKey.Find, self, activated=self._query.setFocus)
        query.addWidget(self._query, 1)
        self._submit = _action(
            "Search", "searchIcons", "search", "Search online for service icons.", color
        )
        self._submit.clicked.connect(self._search)
        query.addWidget(self._submit)
        sources = QHBoxLayout()
        sources.setSpacing(GAP)
        self._filters.addLayout(sources)
        self._catalogue = QComboBox(objectName="iconSource")
        self._catalogue.setAccessibleName("Icon source")
        self._catalogue.setMinimumHeight(ROW)
        self._catalogue.addItems(["All sources", "Bundled", *icon_sources.SOURCES])
        sources.addWidget(self._catalogue, 1)
        sources.addWidget(browse)
        self._status = QLabel(objectName="searchStatus")
        self._status.setWordWrap(True)
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self._status)
        self._ranks = []
        self._icons = _Library()
        self._icons.setAccessibleName("Service icon library")
        self._icons.setIconSize(QSize(28, 28))
        self._icons.setItemDelegate(_LogoDelegate(self._icons))
        self._icons.setUniformItemSizes(True)
        for name, path in sorted(artwork._SERVICES.items()):
            self._icons.addItem(QListWidgetItem(QIcon(str(path)), name))
        self._icons.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._body = QVBoxLayout()
        self._body.setSpacing(GAP)
        self._body.addWidget(self._icons, 1)
        self._body.addWidget(self._detail)
        layout.addLayout(self._body, 1)
        self._catalogue.currentIndexChanged.connect(self._filter)
        self._query.textChanged.connect(self._filter)
        self._icons.itemSelectionChanged.connect(self._select)
        self._icons.itemActivated.connect(self.accept)

        button = QDialogButtonBox.StandardButton
        buttons = QDialogButtonBox(button.Ok | button.Cancel)
        self._ok = buttons.button(button.Ok)
        self._ok.setText("Use Icon")
        self._ok.setDefault(True)
        self._ok.setMinimumHeight(ROW)
        self._ok.setIcon(artwork.glyph("check", self.palette().highlightedText().color()))
        self._ok.setAccessibleName("Use Icon")
        cancel = buttons.button(button.Cancel)
        cancel.setMinimumHeight(ROW)
        cancel.setIcon(artwork.glyph("x", self.palette().buttonText().color()))
        self._ok.setProperty("primary", True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self._reset = None
        if has_custom:
            self._reset = _action(
                "Restore automatic", "restoreIcon", "undo-2",
                "Restore automatic service icon matching.", color,
            )
            self._reset.clicked.connect(self._restore)
            buttons.addButton(self._reset, QDialogButtonBox.ButtonRole.ResetRole)
        layout.addWidget(buttons)
        QWidget.setTabOrder(self._icons, self._mode)
        QWidget.setTabOrder(self._mode, self._retry)
        QWidget.setTabOrder(self._retry, self._reset or self._ok)
        self._filter()
        self._query.setFocus()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        horizontal = QBoxLayout.Direction.LeftToRight
        vertical = QBoxLayout.Direction.TopToBottom
        width = self.contentsRect().width() - 2 * PAGE
        sources = self._filters.itemAt(1).sizeHint().width()
        compact = width < sources + self._submit.sizeHint().width() + 180
        wide = width >= 760
        self._filters.setDirection(vertical if compact else horizontal)
        self._body.setDirection(horizontal if wide else vertical)
        self._body.setAlignment(
            self._detail, Qt.AlignmentFlag.AlignTop if wide else Qt.AlignmentFlag(0)
        )
        self._summary.setDirection(vertical if wide else horizontal)
        self._details.setDirection(vertical if compact or wide else horizontal)
        self._detail.setMinimumWidth(260 if wide else 0)
        alignment = Qt.AlignmentFlag.AlignHCenter if wide else Qt.AlignmentFlag.AlignLeft
        for label in (self._caption, self._metadata):
            label.setAlignment(alignment | Qt.AlignmentFlag.AlignVCenter)
        if self._reset:
            self._reset.setText("Restore" if width < 400 else "Restore automatic")

    @property
    def original(self) -> bool:
        return self._mode.currentIndex() == 0

    def keyPressEvent(self, event):
        if self._query.hasFocus() and event.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            self._submit.click()
            return
        super().keyPressEvent(event)

    def done(self, result):
        self._jobs.cancel()
        super().done(result)

    def _browse(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Choose Icon", "", "Icons (*.png *.webp *.svg *.PNG *.WEBP *.SVG)"
        )
        if not filename:
            return
        self._icons.setCurrentRow(-1)
        path = Path(filename)
        self._show_icon("", QImage(), f"Loading… {_display_text(path.name)}")
        request = _Request(
            self._jobs.preview,
            path,
            partial(service_icons.PreparedIcon, path),
            self._downloaded,
        )
        QThreadPool.globalInstance().start(request.run, 1)

    def _preview_path(self, path: Path, caption: str) -> None:
        try:
            if not path.is_absolute():
                raise ValueError("Expected a local icon path.")
            _, image, _ = service_icons._load(path)
        except (ValueError, OSError):
            self._show_icon("", self._current, "Cannot open icon")
            return
        self._show_icon(str(path), image, caption)

    def _filter(self) -> None:
        self._jobs.search.set()
        self._jobs.search = Event()
        self._failed = []
        self._submit.setText("Search")
        self._icons.clearSelection()
        self._recent = {}
        self._submit.setAccessibleName("Search")
        self._icons.setCurrentRow(-1)
        self._show_icon("", self._current, "Current icon")
        for _ in self._ranks:
            self._icons.takeItem(0)
        self._ranks.clear()
        query = self._query.text().strip().casefold()
        source = self._catalogue.currentText()
        self._bundled = 0
        for index in range(self._icons.count()):
            item = self._icons.item(index)
            visible = (
                source not in icon_sources.SOURCES and query in item.text().casefold()
            )
            item.setHidden(not visible)
            self._bundled += visible
        self._submit.setEnabled(bool(query) and source != "Bundled")
        local = f"{self._bundled} bundled" if self._bundled else "No bundled matches"
        if source == "Bundled":
            self._status.setText(local)
        else:
            prefix = f"{local} · " if source == "All sources" else ""
            self._status.setText(prefix + "Enter a name and press Search to go online.")

    def _search(self) -> None:
        if not self._submit.isEnabled():
            return
        if self._failed:
            sources = self._failed
            self._failed = []
        else:
            self._filter()
            source = self._catalogue.currentText()
            sources = icon_sources.SOURCES if source == "All sources" else (source,)
        self._pending = len(sources)
        self._status.setText("Searching…")
        self._submit.setEnabled(False)
        for name in sources:
            work = partial(
                icon_sources.search, name, self._query.text().strip(), limit=60
            )
            request = _Request(self._jobs.search, name, work, self._results)
            catalogue_pool().start(request.run)

    @Slot(object, object, object)
    def _results(self, token, source, results) -> None:
        if token.is_set():
            return
        self._pending -= 1
        if results is None:
            self._failed.append(source)
        placeholder = artwork.glyph("image", self.palette().placeholderText().color())
        for index, icon in enumerate(results or []):
            rank = (index, icon_sources.SOURCES.index(source))
            position = bisect_left(self._ranks, rank)
            self._ranks.insert(position, rank)
            name = _display_text(icon.name) or "Unnamed icon"
            item = QListWidgetItem(placeholder, f"{source}  ·  {name}")
            item.setToolTip(f"<qt>{escape(name)} · {escape(source)}</qt>")
            item.setData(Qt.ItemDataRole.UserRole, icon)
            self._icons.insertItem(position, item)
        counts = []
        if self._bundled:
            counts.append(f"{self._bundled} bundled")
        if self._ranks:
            counts.append(f"{len(self._ranks)} online")
        if self._pending:
            counts.append(f"Searching… {self._pending} remaining")
        else:
            self._submit.setEnabled(True)
            self._submit.setText("Retry" if self._failed else "Search")
            self._submit.setAccessibleName(self._submit.text())
        if self._failed:
            counts.append("Search failed for " + ", ".join(sorted(self._failed)))
        if self._ranks:
            counts.append("Arrows preview · Enter applies")
        self._status.setText(" · ".join(counts) or "No matches. Try another name.")

    def _select(self) -> None:
        selected = self._icons.selectedItems()
        if not selected:
            self._show_icon("", self._current, "Current icon")
        else:
            item = selected[0]
            icon = item.data(Qt.ItemDataRole.UserRole)
            if icon is not None:
                prepared = self._recent.get(icon)
                if prepared is not None:
                    self._show_icon("", prepared.preview, self._description(icon), prepared)
                    return
                self._show_icon("", QImage(), f"Loading… {self._description(icon)}")
                request = _Request(
                    self._jobs.preview,
                    icon,
                    partial(_fetch_preview, icon),
                    self._downloaded,
                )
                preview_pool().start(request.run)
                return
            path = artwork._SERVICES[item.text()]
            self._preview_path(path, f"{item.text()}\nBundled")

    @staticmethod
    def _description(icon: icon_sources.Icon) -> str:
        name = _display_text(icon.name) or "Unnamed icon"
        source = _display_text(icon.source, 32)
        license_text = _display_text(icon.license, 96) or "License unknown"
        return f"{name}\n{source} · {license_text}"

    @Slot(object, object, object)
    def _downloaded(self, token, icon, prepared) -> None:
        if token.is_set():
            return
        if isinstance(icon, Path):
            if prepared is None:
                self._show_icon("", self._current, "Cannot open icon")
            else:
                caption = f"{_display_text(icon.name)}\nLocal file"
                self._show_icon(str(icon), prepared.preview, caption, prepared)
            return
        selected = self._icons.selectedItems()
        if not selected or selected[0].data(Qt.ItemDataRole.UserRole) != icon:
            return
        if prepared is not None:
            selected[0].setIcon(QIcon(QPixmap.fromImage(prepared.preview)))
            if len(self._recent) >= 4:
                del self._recent[next(iter(self._recent))]
            self._recent[icon] = prepared
            self._show_icon("", prepared.preview, self._description(icon), prepared)
            return
        self._show_icon("", QImage(), f"Preview failed · {self._description(icon)}")
        self._retry.show()

    def _show_icon(
        self,
        path: str,
        image: QImage,
        caption: str,
        prepared: service_icons.PreparedIcon | None = None,
    ) -> None:
        self._jobs.preview.set()
        self._jobs.preview = Event()
        self._retry.hide()
        self.prepared_icon = prepared
        self.selected_remote = prepared.icon if prepared and not path else None
        self.remote_data = prepared.data if prepared else b""
        self.selected_path = path if not image.isNull() else ""
        self._source = image
        self._ok.setEnabled(bool(self.selected_path or prepared))
        title, _, detail = caption.partition("\n")
        self._caption.describe(title)
        self._metadata.describe(detail or "Select an icon or browse local files.")
        self._mode.setEnabled(self._ok.isEnabled())
        self._description_text = caption
        self._render()

    def _render(self) -> None:
        self._preview.setAccessibleName(
            f"Icon preview, {self._description_text}, {self._mode.currentText()}"
        )
        icon = service_icons._image_icon(
            self._source, self.original or not self._ok.isEnabled()
        )
        self._preview.setPixmap(icon.pixmap(64, 64))

    def _restore(self) -> None:
        self._show_icon("", self._current, "Current icon")
        self.remove_requested = True
        super().accept()

    def accept(self) -> None:
        if self.selected_path or self.selected_remote:
            super().accept()

    def reject(self) -> None:
        self._show_icon("", self._current, "Current icon")
        super().reject()
