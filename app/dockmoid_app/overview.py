import re
from ipaddress import ip_address

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QFrame, QGridLayout, QLabel, QProgressBar, QScrollArea, QVBoxLayout, QWidget,
)

from .artwork import glyph
from .components import EmptyState, Section, _DataLabel
from .theme import GAP, SECTION, TIGHT


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _lines(value):
    items = value if isinstance(value, list) else _text(value).split(",")
    return "\n".join(filter(None, map(_text, items)))


def _dict(value):
    return value if isinstance(value, dict) else {}


def _address(value):
    try:
        return str(ip_address(_text(value)))
    except ValueError:
        return ""


def _networks(value):
    rows = []
    for name, details in _dict(value).items():
        if not re.fullmatch(r"[\w.-]+", _text(name)) or not isinstance(details, dict):
            continue
        ips = [_address(details.get(key)) for key in ("IPAddress", "GlobalIPv6Address")]
        rows.append(" · ".join(filter(None, (name, ", ".join(filter(None, ips))))))
    return "\n".join(rows)


def _ports(value):
    rows = []
    for target, bindings in _dict(value).items():
        if not re.fullmatch(r"\d{1,5}/(?:tcp|udp|sctp)", _text(target)):
            continue
        if not bindings:
            rows.append(target)
        if not isinstance(bindings, list):
            continue
        for binding in bindings:
            host = _address(_dict(binding).get("HostIp"))
            port = _text(_dict(binding).get("HostPort"))
            if re.fullmatch(r"\d{1,5}", port):
                prefix = f"[{host}]:" if ":" in host else (f"{host}:" if host else "")
                rows.append(f"{prefix}{port}->{target}")
    return "\n".join(rows)


def _mounts(value):
    if not isinstance(value, list):
        return ""
    rows = []
    for mount in value:
        paths = [_text(_dict(mount).get(key)) for key in ("Source", "Destination")]
        rows.append(" → ".join(path for path in paths if path.startswith("/")))
    return "\n".join(filter(None, rows))


def _icon():
    label = QLabel()
    label.setFixedSize(SECTION, SECTION)
    return label


class Overview(QScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("inspector")
        self.setAccessibleName("Container overview")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.empty = EmptyState("Select a container", "")
        layout.addWidget(self.empty)
        self.fields = {}
        self.icons = {}
        self.groups = []
        for title, facts in (
            ("Summary", {"Status": "activity", "Health": "heart-pulse", "Project": "folder-kanban", "Service": "workflow"}),
            ("Networking", {"Ports": "plug", "Networks": "network"}),
            ("Storage", {"Mounts": "hard-drive"}),
        ):
            section = Section(title)
            layout.addWidget(section)
            grid = QGridLayout()
            grid.setHorizontalSpacing(GAP)
            grid.setVerticalSpacing(TIGHT)
            grid.setColumnStretch(2, 1)
            section.body.addLayout(grid)
            self.groups.append((section, grid, facts))
            for index, (field, name) in enumerate(facts.items()):
                icon = _icon()
                self.icons[name] = icon
                key = QLabel(field, objectName="caption")
                value = _DataLabel(objectName="value")
                grid.addWidget(icon, index * 2, 0, Qt.AlignmentFlag.AlignTop)
                grid.addWidget(key, index * 2, 1, Qt.AlignmentFlag.AlignTop)
                grid.addWidget(value, index * 2, 2)
                self.fields[field] = icon, key, value
        self.usage = Section("Usage")
        layout.addWidget(self.usage)
        layout.addStretch()
        self.metrics = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.metrics.setSpacing(GAP)
        self.usage.body.addLayout(self.metrics)
        self.gauge = _icon()
        self.metrics.addWidget(self.gauge, 0, Qt.AlignmentFlag.AlignTop)
        self.meters = {}
        for title in ("CPU", "Memory"):
            group = QWidget()
            column = QBoxLayout(QBoxLayout.Direction.TopToBottom, group)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(TIGHT)
            caption = _DataLabel()
            bar = QProgressBar()
            bar.setAccessibleName(title)
            bar.setRange(0, 1000)
            bar.setFixedHeight(GAP)
            bar.setTextVisible(False)
            column.addWidget(caption)
            column.addWidget(bar)
            self.metrics.addWidget(group, 1)
            self.meters[title] = group, caption, bar
        self.memory = _DataLabel()
        self.usage.body.addWidget(self.memory)
        self.setWidget(body)
        body.setAutoFillBackground(False)
        QApplication.instance().paletteChanged.connect(self._refresh_colors, Qt.ConnectionType.QueuedConnection)
        self.clear()

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_colors(QApplication.palette())
        self._align_fields()

    def _refresh_colors(self, palette):
        muted = palette.placeholderText().color()
        for name, icon in self.icons.items():
            icon.setPixmap(glyph(name, muted).pixmap(SECTION, SECTION))
        dark = palette.alternateBase().color().lightness() < 128
        cyan, purple = ("#24d0df", "#e98aff") if dark else ("#006c79", "#852e9e")
        self.gauge.setPixmap(glyph("gauge", QColor(cyan)).pixmap(SECTION, SECTION))
        for title, color in (("CPU", cyan), ("Memory", purple)):
            _, caption, bar = self.meters[title]
            colors = QPalette(palette)
            colors.setColor(QPalette.ColorRole.WindowText, QColor(color))
            colors.setColor(QPalette.ColorRole.Highlight, QColor(color))
            caption.setPalette(colors)
            bar.setPalette(colors)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._align_fields()

    def _align_fields(self):
        width = self.viewport().width()
        direction = QBoxLayout.Direction
        compact = width < self.fontMetrics().horizontalAdvance("CPU 1000.0%   RAM 100.0%") + 2 * SECTION + GAP
        self.metrics.setDirection(direction.TopToBottom if compact else direction.LeftToRight)
        self.gauge.setVisible(not compact and any(not group.isHidden() for group, _, _ in self.meters.values()))
        key_width = max(key.sizeHint().width() for _, key, _ in self.fields.values())
        for section, grid, facts in self.groups:
            grid.setColumnMinimumWidth(1, key_width)
            margins = section.body.contentsMargins()
            available = width - margins.left() - margins.right() - SECTION - 2 * GAP - key_width
            for index, title in enumerate(facts):
                _, _, value = self.fields[title]
                metrics = value.fontMetrics()
                stacked = any(metrics.horizontalAdvance(line) > available for line in value.text().splitlines())
                row = index * 2
                position = (row + 1, 0, 1, 3) if stacked else (row, 2, 1, 1)
                if grid.getItemPosition(grid.indexOf(value)) != position:
                    grid.removeWidget(value)
                    grid.addWidget(value, *position)

    def clear(self):
        self.set_record({})
        self.verticalScrollBar().setValue(0)

    def set_record(self, record, inspect_data=None):
        record = _dict(record)
        project = _text(record.get("Project"))
        service = _text(record.get("Service"))
        inspect = _dict(inspect_data)
        network = _dict(inspect.get("NetworkSettings"))
        health = _text(_dict(_dict(inspect.get("State")).get("Health")).get("Status"))
        health = health or _text(record.get("Health"))
        values = {
            "Health": health if health in ("healthy", "unhealthy", "starting") else "",
            "Status": _text(record.get("Status")) or _text(record.get("State")),
            "Project": " / ".join(filter(None, (project, service))) if project else "",
            "Service": service if not project else "",
            "Ports": _lines(record.get("Ports")) or _ports(network.get("Ports")),
            "Networks": _networks(network.get("Networks")) or _lines(record.get("Networks")),
            "Mounts": _mounts(inspect.get("Mounts")) or _lines(record.get("Mounts")),
        }
        for title, (icon, key, label) in self.fields.items():
            text = values.get(title, "")
            label.setText(text)
            label.setAccessibleName(f"{title}: {text}" if text else "")
            icon.setVisible(bool(text))
            key.setVisible(bool(text))
            label.setVisible(bool(text))
        for section, _, facts in self.groups:
            section.setVisible(any(values[title] for title in facts))
        memory = _text(record.get("MemoryUsage"))
        self.memory.setText(f"RAM used  {memory}" if memory else "")
        self.memory.setVisible(bool(memory))
        available = bool(memory)
        for title, (group, caption, bar) in self.meters.items():
            sample = record.get(title)
            valid = type(sample) in (int, float) and 0 <= sample < 1e9
            group.setVisible(valid)
            name = "RAM" if title == "Memory" else title
            caption.setText(f"{name} {sample:.1f}%" if valid else "")
            bar.setAccessibleDescription(caption.text())
            bar.setValue(round(min(sample, 100) * 10) if valid else 0)
            available |= valid
        self.usage.setVisible(available)
        self.empty.title.setText("No overview data" if record or inspect else "Select a container")
        self.empty.setVisible(not available and not any(values.values()))
        self._align_fields()
