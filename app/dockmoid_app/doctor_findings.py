import re
from functools import partial

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from .artwork import glyph
from .components import ActionButton, Pill
from .theme import GAP, PAGE, SECTION, TIGHT
from .models import state_colours
from .resource_details import ContainerLink, DetailLabel


class _FindingAction(ActionButton):
    def __init__(self, title, target, cid, signal, *, enabled=True):
        super().__init__(title)
        self._cid = cid
        self.setAccessibleName(target)
        self.setAutoDefault(True)
        self.clicked.connect(partial(signal.emit, cid))
        self.set_available(enabled)

    def set_available(self, enabled):
        description = f"Container ID {self._cid}"
        if not enabled:
            description = f"{self.text()} is unavailable. {description}"
        self.set_availability(enabled, description)


class _FindingRow(QFrame):
    def __init__(self, *, service):
        super().__init__()
        self.service = service
        layout = QVBoxLayout(self)
        self.setObjectName("section")
        layout.setContentsMargins(GAP, GAP, GAP, GAP)
        layout.setSpacing(GAP)
        self.summary = QVBoxLayout()
        self.summary.setSpacing(TIGHT)
        layout.addLayout(self.summary)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(TIGHT)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.actions.count():
            return
        width = self.contentsRect().marginsRemoved(self.layout().contentsMargins()).width() - self.layout().spacing()
        action_width = self.actions.sizeHint().width()
        wide = width >= action_width + self.fontMetrics().averageCharWidth() * 48
        direction = QBoxLayout.Direction
        if self.service:
            self.summary.setDirection(direction.LeftToRight if wide else direction.TopToBottom)
            self.summary.setSpacing(SECTION if wide else TIGHT)
            self.summary.setStretch(0, int(wide))
            self.summary.setStretch(1, int(wide))
        trailing = wide or (self.service and width >= action_width + self.fontMetrics().averageCharWidth() * 28)
        self.layout().setStretch(0, int(trailing))
        self.layout().setDirection(direction.LeftToRight if trailing else direction.TopToBottom)


class _FindingPill(Pill):
    def _update_colours(self):
        super()._update_colours()
        if self.text() != "Failed":
            return
        foreground, background = state_colours("dead")
        self.setStyleSheet(self.styleSheet() +
                           f"QLabel#pill {{ background: {background}; color: {foreground}; }}"
                           f"QLabel#pill:focus {{ border-color: {foreground}; }}")


def _finding(record):
    state = (record.get("State") or "").lower()
    status = (record.get("Status") or "").lower()
    health = (record.get("Health") or "").lower()
    if not state or state == status or state == "unknown":
        state = status.partition(" ")[0]
    if "unhealthy" in (health, state, status) or re.search(r"\((?:health: )?unhealthy\)", status):
        return "Unhealthy", "Review the latest health check output."
    if state == "restarting":
        return "Restarting", "Check recent logs and the restart policy."
    if state == "paused" or "(paused)" in status:
        return "Paused", "Confirm whether the pause is intentional."
    if state in ("dead", "failed"):
        return state.title(), "Review the last exit and container logs."
    match = re.match(r"exited\s*\(([0-9]{1,3})\)", status)
    if state == "exited" and match and int(match[1]) not in (0, 130, 137, 143):
        return "Failed", f"Exit code {match[1]} · Check the final log lines."
    return None


class DoctorFindings(QWidget):
    open_container = Signal(str)
    view_logs = Signal(str)
    diagnose = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._diagnosis_enabled = True
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(GAP)
        header = QHBoxLayout()
        header.setSpacing(GAP)
        layout.addLayout(header)
        icon = QLabel()
        icon.setPixmap(glyph("stethoscope", self.palette().link().color()).pixmap(SECTION, SECTION))
        header.addWidget(icon)
        self._title = QLabel(objectName="sectionTitle")
        header.addWidget(self._title)
        self._count = QLabel(objectName="caption")
        self._count.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self._count, 1)
        self._list = QScrollArea()
        self._list.setFrameShape(QFrame.Shape.NoFrame)
        self._list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._list.setAccessibleName("Container findings")
        self._list.setWidgetResizable(True)
        layout.addWidget(self._list)
        self.set_records([])

    def set_diagnosis_enabled(self, enabled: bool) -> None:
        self._diagnosis_enabled = enabled
        for button in self._list.findChildren(_FindingAction, "diagnose"):
            button.set_available(enabled)

    def set_records(self, containers):
        content = QWidget()
        rows = QVBoxLayout(content)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        for record in containers:
            finding = _finding(record)
            if finding:
                rows.addWidget(self._row(record, *finding))
        count = rows.count()
        services = bool(containers) and not count
        self._title.setText("Services" if services else "Needs attention")
        self._list.setAccessibleName("Services" if services else "Container findings")
        self._count.setText(f"{count} of {len(containers)}" + (" need attention" if services else ""))
        if services:
            for record in containers:
                if record.get("ID"):
                    rows.addWidget(self._row(record, record.get("State") or "Unknown", record.get("Status") or "",
                                             service=True))
        if not rows.count():
            message = "No attention signals in this inventory." if containers else "No containers in inventory."
            empty = QLabel(message, objectName="muted")
            empty.setWordWrap(True)
            empty.setContentsMargins(PAGE, TIGHT, PAGE, TIGHT)
            rows.addWidget(empty)
        rows.addStretch()
        self._list.setWidget(content)

    def _row(self, record, state, reason, *, service=False):
        row = _FindingRow(service=service)
        layout = row.summary
        header = QHBoxLayout()
        layout.addLayout(header)
        cid = record.get("ID")
        if cid:
            link = ContainerLink(record)
            link.setAccessibleDescription(f"{state}. {reason}")
            link.clicked.connect(partial(self.open_container.emit, cid))
            header.addWidget(link, 1)
        else:
            label = DetailLabel(objectName="sectionTitle")
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.set_value(record.get("Names") or "Unnamed container")
            header.addWidget(label, 1)
        header.addWidget(_FindingPill(state))
        if service:
            detail = DetailLabel(objectName="muted")
            detail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            detail.setTextFormat(Qt.TextFormat.PlainText)
            detail.set_value(reason)
        else:
            detail = QLabel(reason, objectName="muted")
            detail.setWordWrap(True)
        if cid:
            detail.setContentsMargins(GAP, 0, 0, 0)
        layout.addWidget(detail)
        if cid:
            actions = row.actions
            row.layout().addLayout(actions)
            name = record.get("Names") or cid
            logs = _FindingAction("View logs", f"View logs for {name}", cid, self.view_logs)
            diagnosis = _FindingAction("Diagnose", f"Diagnose {name}", cid, self.diagnose,
                                       enabled=self._diagnosis_enabled)
            diagnosis.setObjectName("diagnose")
            actions.addWidget(logs)
            actions.addWidget(diagnosis)
        return row
