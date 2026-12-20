import re
from functools import partial
from html import escape
from time import monotonic

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QContextMenuEvent, QFont, QFontMetrics, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFrame,
    QScrollArea,
    QToolButton,
    QWidget,
)

from . import artwork
from .artwork import glyph
from .engine import available_actions
from .theme import GAP, ROW, TIGHT

_SECTIONS = ("Needs Attention", "Running", "Stopped", "Created")
_STATES = {
    "Running": ("circle-play", "#44d894", "#08754c"),
    "Stopped": ("circle-stop", "#ff8282", "#b12c3c"),
    "Created": ("circle-plus", "#69baff", "#136cb0"),
    "Needs Attention": ("circle-alert", "#ffc14d", "#925500"),
}
_ACTION_SIZE = max(36, ROW)
_ALIGN = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft


def _state_style(status, dark):
    if status in ("Paused", "Restarting"):
        status = "Needs Attention"
    symbol, night, day = _STATES.get(status, ("circle-alert", "#ff8282", "#b12c3c"))
    return symbol, QColor(night if dark else day)


def _near_black(icon):
    image = icon.pixmap(16, 16).toImage()
    visible = black = 0
    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixelColor(x, y)
            if pixel.alpha() >= 128:
                visible += 1
                black += pixel.value() < 72
    return visible > 0 and black >= 0.75 * visible


def _status(record):
    state = record.get("State", "").lower()
    text = record.get("Status", "").lower()
    if "unhealthy" in text or record.get("Health") == "unhealthy" or state == "unhealthy":
        return "Unhealthy"
    code = re.search(r"exited\s*\((\d+)\)", text)
    if state in ("dead", "failed") or (state == "exited" and code and int(code[1]) not in (0, 130, 137, 143)):
        return "Failed"
    if state in ("restarting", "paused", "running", "created"):
        return state.title()
    return "Stopped"


def _tint(color, alpha):
    result = QColor(color)
    result.setAlpha(alpha)
    return result


def _text(painter, rect, value):
    if rect.width() > 0:
        painter.drawText(rect, _ALIGN, painter.fontMetrics().elidedText(value, Qt.TextElideMode.ElideRight, rect.width()))


class _Button(QAbstractButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setCheckable(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right):
            event.ignore()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)

    def background(self, painter, card=False):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        ink = palette.windowText().color()
        accent = palette.link().color()
        selected = self.isChecked() and isinstance(self, _Service)
        hover = self.underMouse()
        fill = _tint(ink, 30 if hover else 14 if card else 0)
        border = _tint(ink, 80 if hover else 0)
        if selected:
            fill = palette.highlight().color()
            border = accent
        painter.setBrush(fill)
        painter.setPen(QPen(ink, 2) if self.hasFocus() else QPen(border))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), TIGHT, TIGHT)
        painter.setPen(ink)
        return ink


class _Header(_Button):
    def __init__(self, parent, title, count, project, folded):
        super().__init__(parent)
        self.title = title
        self.count = str(count)
        self.setAccessibleName(f"{title} ({count})")
        self.setChecked(not folded)
        self.toggled.connect(self.describe)
        self.describe()
        self.project = project

    def describe(self):
        verb = "Collapse" if self.isChecked() else "Expand"
        self.setAccessibleDescription(verb)
        self.setToolTip(escape(f"{verb} {self.accessibleName()}"))

    def paintEvent(self, event):
        p = QPainter(self)
        ink = self.background(p)
        dark = self.palette().window().color().lightness() < 128
        if self.project:
            symbol, color = "folder", self.palette().link().color()
        else:
            symbol, color = _state_style(self.title, dark)

        y = self.height() // 2
        glyph("chevron-down" if self.isChecked() else "chevron-right", ink).paint(p, 6, y-7, 14, 14)
        glyph(symbol, color).paint(p, 24, y-8, 16, 16)
        font = self.font()
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        count_width = p.fontMetrics().horizontalAdvance(self.count)
        edge = self.width() - GAP - count_width
        _text(p, QRect(40 + TIGHT, 0, edge - 40 - TIGHT - GAP, self.height()), self.title)
        p.setPen(color)
        p.drawText(QRect(edge, 0, count_width, self.height()), _ALIGN, self.count)


class _Service(_Button):
    def __init__(self, view, record):
        super().__init__(view.widget())
        self.view = view
        self._last_keyboard_context = None
        self.identifier = record["ID"]
        self.clicked.connect(partial(view._choose, self.identifier))
        self.icon = QIcon()
        self.needs_backing = False
        self.refresh(record)
        allowed = available_actions(record)
        self.mutation = None
        for verb, symbol in (("start", "play"), ("stop", "square")):
            if allowed[verb][0] and self.identifier:
                self.mutation = self._control(view, verb, symbol, verb.title())
        self.more = self._control(view, "more", "ellipsis-vertical", "More actions for")
        self.read_only(view._read_only)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.ContextMenu:
            self.contextMenuEvent(event)
            return True
        return super().eventFilter(watched, event)

    def contextMenuEvent(self, event):
        event.accept()
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            self._keyboard_context(event.type())
            return
        self._last_keyboard_context = None
        self.view.context_requested.emit(self.identifier, event.globalPos())

    def keyPressEvent(self, event):
        if (event.key() == Qt.Key.Key_Menu or
                (event.key() == Qt.Key.Key_F10 and event.modifiers() == Qt.KeyboardModifier.ShiftModifier)):
            event.accept()
            if not event.isAutoRepeat():
                self._keyboard_context(event.type())
            return
        super().keyPressEvent(event)

    def _keyboard_context(self, source):
        now = monotonic()
        previous = self._last_keyboard_context
        if previous and previous[0] != source and now - previous[1] < 0.25:
            self._last_keyboard_context = None
            return
        self._last_keyboard_context = (source, now)
        self.view.context_requested.emit(self.identifier, self.mapToGlobal(self.rect().center()))

    def refresh_icon(self):
        icon = artwork.service_icon(self.record)
        if icon.cacheKey() != self.icon.cacheKey():
            self.icon = icon
            self.needs_backing = _near_black(icon)
            self.update()

    def refresh(self, record):
        self.record = record
        self.status = _status(record)
        self.setAccessibleName(record.get("Names") or record.get("Service") or record["ID"])
        self.refresh_icon()
        self.metrics = (("CPU", record.get("CPU")), ("RAM", record.get("Memory")))
        self.project = " / ".join(filter(None, (record.get("Project"), record.get("Service"))))
        self.details = [line for line in (record.get("Image"), self.project, record.get("Ports")) if line]
        service = record.get("Service")
        self.context = record.get("Image") or record.get("Project")
        if service and service != self.accessibleName():
            self.context = service
        raw = record.get("Status") or ""
        self.diagnostics = [raw if raw.casefold() != self.status.casefold() else "", self.identifier]
        usage = [f"{label} {value:.2f}%" if value is not None else f"{label} unavailable"
                 for label, value in self.metrics]
        lines = [self.status, *self.diagnostics, *self.details, *usage]
        description = "\n".join(filter(None, lines))
        self.setAccessibleDescription(description)
        self.setToolTip(escape(self.accessibleName() + "\n" + description))
        self.update()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            for button in self.findChildren(QToolButton):
                button.setIcon(glyph(button.property("symbol"), self.palette().windowText().color()))

    def _control(self, view, verb, symbol, label):
        button = QToolButton(self)
        button.installEventFilter(self)
        button.setObjectName("tool")
        button.setProperty("symbol", symbol)
        button.setAutoRaise(True)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAccessibleName(f"{label} {self.accessibleName()}")
        button.setToolTip(escape(button.accessibleName()))
        button.setIcon(glyph(symbol, self.palette().windowText().color()))
        button.clicked.connect(partial(view._request, self.identifier, verb))
        return button

    def read_only(self, enabled):
        if self.mutation:
            self.mutation.setEnabled(not enabled)
            suffix = " (read-only)" if enabled else ""
            self.mutation.setToolTip(escape(self.mutation.accessibleName() + suffix))

    def arrange(self, grid, level, width):
        self.grid = grid
        self.level = level
        self.title_font = self.font()
        self.title_font.setWeight(QFont.Weight.DemiBold)
        metrics = self.fontMetrics()
        line = self.line = max(metrics.height(), QFontMetrics(self.title_font).height(), 16)
        self.split = not grid and width >= 440
        self.lines = self.details.copy() if level >= 2 else []
        self.secondary = self.context
        if self.split and level >= 2:
            self.secondary = self.project
            if self.project:
                self.lines.remove(self.project)
        if grid and level == 1 and not self.has_usage():
            self.lines = self.details[:2]
        if level == 3:
            self.lines.extend(filter(None, self.diagnostics))
        self.right = width - 2 * _ACTION_SIZE - 2 * TIGHT
        self.label_width = max(metrics.horizontalAdvance(label) for label, _ in self.metrics) + TIGHT
        self.value_width = metrics.horizontalAdvance("1000.00%")
        meter_width = self.label_width + 72 + GAP + self.value_width
        self.meter_column = not grid and level and self.right >= meter_width + max(400, 22 * line)
        self.meters = level and self.has_usage() and (grid or self.meter_column)
        if self.meter_column:
            self.right -= meter_width + GAP
        self.inline = self.split or (not grid and not level)
        self.subtitle = self.split and level and self.secondary
        double = not self.inline or self.subtitle or (self.meters and not grid)
        self.top = max(_ACTION_SIZE, (2 if double else 1) * line + 2 * TIGHT)
        if grid:
            self.top = max(self.top, 40 + 2 * TIGHT)
        y = (self.top - _ACTION_SIZE) // 2
        right = width - TIGHT - _ACTION_SIZE
        self.more.setGeometry(right, y, _ACTION_SIZE, _ACTION_SIZE)
        if self.mutation:
            self.mutation.setGeometry(right - _ACTION_SIZE, y, _ACTION_SIZE, _ACTION_SIZE)
        extra = len(self.lines) + (2 if grid and self.meters else 0)
        return self.top + (extra * line + TIGHT if extra else 0)

    def has_usage(self):
        return self.record.get("State") == "running" and any(value is not None for _, value in self.metrics)

    def _meters(self, p, x, y, end, ink, dark):
        line = self.line
        colors = ("#25cce0", "#ea81ff") if dark else ("#007d90", "#9929a5")
        start = x + self.label_width
        track_width = max(0, end - start - GAP - self.value_width)
        for (label, value), color in zip(self.metrics, colors):
            p.setPen(_tint(ink, 195))
            p.drawText(QRect(x, y, self.label_width, line), _ALIGN, label)
            track = QRect(start, y + line // 2 - 2, track_width, 4)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_tint(ink, 40))
            p.drawRoundedRect(track, 2, 2)
            if track_width and value is not None and value > 0:
                track.setWidth(max(2, round(track_width*min(value/100, 1))))
                p.setBrush(QColor(color))
                p.drawRoundedRect(track, 2, 2)
            p.setPen(ink)
            text = f"{value:.2f}%" if value is not None else "—"
            value_rect = QRect(start + track_width + GAP, y, end - start - track_width - GAP, line)
            p.drawText(value_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
            y += line

    def paintEvent(self, event):
        p = QPainter(self)
        ink = self.background(p, self.grid)
        dark = self.palette().window().color().lightness() < 128
        line = self.line
        symbol, color = _state_style(self.status, dark)
        top = self.top
        size = 32 if self.grid else 24
        icon_x = GAP + (TIGHT + 2 if self.grid else 2)
        if dark and self.needs_backing:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_tint(ink, 115))
            p.drawRoundedRect(icon_x - 2, (top - size) // 2 - 2, size + 4, size + 4, TIGHT, TIGHT)
        self.icon.paint(p, icon_x, (top - size) // 2, size, size)
        x = icon_x + size + GAP
        right = self.right
        if self.meter_column and self.meters:
            self._meters(p, right + GAP, top // 2 - line, self.width() - 2 * _ACTION_SIZE - GAP, ink, dark)
        end = x + (right - x) // 2 if self.split else right
        if not self.split and self.inline:
            end -= 16 + TIGHT
        title_y = (top - line) // 2 if self.inline and not self.subtitle else top // 2 - line
        p.setFont(self.title_font)
        p.setPen(ink)
        _text(p, QRect(x, title_y, end - x - TIGHT, line), self.accessibleName())
        p.setFont(self.font())
        status = self.record.get("Status", "")
        match = re.search(r"(\d+)\s*(second|minute|hour|day|week|month|year)s?", status, re.IGNORECASE)
        age = match[1] + ("mo" if match[2].lower() == "month" else match[2][0]) if match else ""
        if self.subtitle:
            p.setPen(_tint(ink, 205))
            _text(p, QRect(x, top//2, end-x-8, line), self.secondary)
        inline = self.inline
        sx = end if inline else x
        sy = (top-line)//2 if inline else top//2
        glyph(symbol, color).paint(p, sx, sy+line//2-8, 16, 16)
        if self.level or self.split or self.grid:
            if self.status in ("Failed", "Unhealthy"):
                p.setFont(self.title_font)
                p.setPen(QColor("#ffbaba" if dark else "#86152b"))
            else:
                p.setPen(ink)
            label = self.status + (f" · {age}" if age and self.level < 3 else "")
            _text(p, QRect(sx+20, sy, right-sx-20, line), label)
            p.setFont(self.font())
        y = top
        if self.grid and self.meters:
            self._meters(p, GAP, y, self.width() - GAP, ink, dark)
            y += 2*line
        p.setPen(_tint(ink, 205))
        left = GAP if self.grid else x
        right = self.width() - GAP
        for text in self.lines:
            _text(p, QRect(left, y, right-left, line), text)
            y += line


class InventoryView(QScrollArea):
    selected = Signal(str)
    action = Signal(str, str)
    context_requested = Signal(str, QPoint)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAccessibleName("Services")
        self.setWidget(QWidget())
        self.widget().setAutoFillBackground(False)
        self._read_only = False
        self._selection = None
        self._records = []
        self._mode = "list"
        self._level = 1
        self._folded = set()
        self._items = []

    def select_id(self, identifier):
        self._selection = identifier
        for item in self._items:
            if isinstance(item, _Service):
                item.setChecked(item.identifier == identifier)

    def _choose(self, identifier):
        self.select_id(identifier)
        self.selected.emit(identifier)

    def _request(self, identifier, verb):
        if verb == "more" or not self._read_only:
            self.action.emit(identifier, verb)

    def set_read_only(self, enabled):
        self._read_only = enabled
        for item in self._items:
            if isinstance(item, _Service):
                item.read_only(enabled)

    def refresh_icons(self):
        for item in self._items:
            if isinstance(item, _Service):
                item.refresh_icon()

    def set_records(self, records):
        records = [dict(record) for record in records]
        if records == self._records:
            return
        old = self._records
        self._records = records
        stable = ("ID", "Names", "Project", "Service", "State")
        if len(old) == len(records) and all(
            _status(a) == _status(b) and all(a.get(k) == b.get(k) for k in stable)
            for a, b in zip(old, records)
        ):
            by_id = {record["ID"]: record for record in records}
            for item in self._items:
                if isinstance(item, _Service):
                    item.refresh(by_id[item.identifier])
            self._layout()
            return
        self._build()

    def set_detail(self, level):
        self._level = level
        self._layout()

    def set_mode(self, mode):
        if mode != self._mode:
            self._mode = mode
            self._build()

    def _focused_item(self):
        focus = QApplication.focusWidget()
        if isinstance(focus, QToolButton):
            focus = focus.parentWidget()
        return focus if focus in self._items else None

    def _build(self):
        bar = self.verticalScrollBar()
        scroll = bar.value()
        focused = self._focused_item()
        control = QApplication.focusWidget()
        if focused is not None:
            offset = focused.y() - scroll
            self.setFocus()
        for item in self._items:
            item.hide()
            item.deleteLater()
        self._items = []
        if self._mode == "grid":
            self._items = [_Service(self, record) for record in self._records]
        else:
            self._build_sections()
        self.select_id(self._selection)
        self._layout()
        if focused is not None:
            for item in self._items:
                if item.identifier != focused.identifier or item.isHidden():
                    continue
                target = item
                if isinstance(control, QToolButton):
                    button = next((child for child in item.findChildren(QToolButton)
                                   if child.property("symbol") == control.property("symbol")), None)
                    if button and button.isEnabled():
                        target = button
                target.setFocus()
                scroll = item.y() - offset
                break
        bar.setValue(scroll)

    def _build_sections(self):
        project = self._mode == "groups"
        sections = {} if project else {name: [] for name in _SECTIONS}
        for record in self._records:
            if project:
                key = record.get("Project") or None
            else:
                state = _status(record)
                key = state if state in _SECTIONS else _SECTIONS[0]
            sections.setdefault(key, []).append(record)
        for key, members in sections.items():
            if not members:
                continue
            group = (self._mode, key)
            header = _Header(self.widget(), key or "Standalone", len(members), project, group in self._folded)
            header.identifier = group
            header.toggled.connect(partial(self._toggle, group))
            self._items.append(header)
            self._items.extend(_Service(self, record) for record in members)

    def _toggle(self, group, expanded):
        if expanded:
            self._folded.discard(group)
        else:
            self._folded.add(group)
        self._layout()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and hasattr(self, "_items"):
            self._layout()

    def _layout(self):
        width = self.viewport().width()
        grid = self._mode == "grid"
        minimum = max(240 if self._level == 0 else 264, 14 * self.fontMetrics().height())
        self._columns = max(1, (width + GAP) // (minimum + GAP)) if grid else 1
        gap = GAP if grid else 0
        y = 0
        expanded = True
        for start in range(0, len(self._items), self._columns):
            row = self._items[start:start + self._columns]
            if isinstance(row[0], _Header):
                expanded = row[0].isChecked()
            elif not expanded:
                row[0].hide()
                continue
            cell = (width + gap) // self._columns - gap
            height = max(max(ROW, item.fontMetrics().height() + 2 * TIGHT) if isinstance(item, _Header)
                         else item.arrange(grid, self._level, cell) for item in row)
            for column, item in enumerate(row):
                item.setGeometry(column * (cell + gap), y, cell, height)
                item.show()
                item.update()
            y += height + gap
        self.widget().resize(width, max(0, y - gap))

    def keyPressEvent(self, event):
        key = event.key()
        steps = {Qt.Key.Key_Down: self._columns, Qt.Key.Key_Up: -self._columns,
                 Qt.Key.Key_Right: 1, Qt.Key.Key_Left: -1}
        if key not in steps:
            super().keyPressEvent(event)
            return
        focused = self._focused_item()
        rows = [item for item in self._items
                if item.isVisible() and (isinstance(item, _Service) or item is focused)]
        if not rows:
            return
        current = rows.index(focused) if focused in rows else None
        if current is None:
            current = next((i for i, row in enumerate(rows) if row.isChecked()), None)
        index = 0 if current is None else max(0, min(len(rows)-1, current+steps[key]))
        target = rows[index]
        if isinstance(target, _Header):
            return
        target.setFocus()
        self.ensureWidgetVisible(target, 0, 4)
        self._choose(target.identifier)
