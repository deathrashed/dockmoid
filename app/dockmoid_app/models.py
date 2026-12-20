from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication

from . import artwork, theme
from .engine import STATE_ORDER
from .inventory import _status


CONTAINER_COLUMNS = ("Name", "Image", "State", "Status", "Ports")
RESOURCE_COLUMNS = ("Name", "ID", "Details")
_RESOURCE_TITLES = {
    "image": {"Name": "Image", "ID": "Image ID", "Details": "Size"},
    "volume": {"Name": "Volume", "Details": "Driver"},
    "network": {"Name": "Network", "ID": "Network ID", "Details": "Driver"},
}
Role = Qt.ItemDataRole
_CONTAINER_KEYS = ("Names", "Image", "State", "Status", "Ports")
_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


def state_colours(state):
    dark = QGuiApplication.palette().window().color().lightness() < 128
    state = str(state).strip().casefold()
    if state == "running":
        return ("#63dfb5", "#1d493a") if dark else ("#096344", "#dcf6e9")
    if state in {"dead", "restarting", "unhealthy"}:
        return ("#ff9999", "#4b292d") if dark else ("#a12530", "#ffe5e5")
    if state == "created":
        return (theme.PERANO, theme.SHARK) if dark else (theme.LIGHT_LINK, theme.TITAN_WHITE)
    return (theme.QUILL_GRAY, theme.MASALA) if dark else (theme.MASALA, theme.QUILL_GRAY)


def _cell_data(role, column, value, record, *, container=False, title=None):
    if role == Role.DisplayRole:
        if container and column == "Status" and isinstance(value, str):
            status = value.rstrip()
            if status.casefold().endswith("(unhealthy)"):
                detail = status[:-len("(unhealthy)")].rstrip()
                return f"Unhealthy · {detail}" if detail else "Unhealthy"
        return value
    if role == Role.TextAlignmentRole:
        if column in {"Stars", "Pulls"} or title == "Size":
            return _RIGHT
        if column in {"State", "Official"}:
            return Qt.AlignmentFlag.AlignCenter
        return _LEFT
    if role == Role.ForegroundRole and column == "State":
        return QColor(state_colours(value)[0])
    if role == Role.ForegroundRole and container and column == "Status":
        if _status(record) in {"Failed", "Unhealthy"}:
            return QColor(state_colours("unhealthy")[0])
    if role == Role.ToolTipRole:
        identifier = record.get("ID", "") if container else ""
        text = "" if value is None else str(value)
        return f"{text}\nID: {identifier}" if identifier and text else text or identifier
    if role == Role.AccessibleTextRole:
        name = record.get("Names" if container else "Name")
        prefix = f"{name}, " if name and column != "Name" else ""
        text = "Not provided" if value is None or value == "" else value
        return f"{prefix}{title or column}: {text}"
    return None


class ContainerModel(QAbstractTableModel):
    def __init__(self, parent=None, grouped=True):
        super().__init__(parent)
        self._containers = []
        self._icons = {}
        self._rows = []
        self._query = ""
        self.grouped = grouped

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return len(CONTAINER_COLUMNS)

    def headerData(self, section, orientation, role=Role.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Role.DisplayRole:
            return CONTAINER_COLUMNS[section]
        return None

    def data(self, index, role=Role.DisplayRole):
        if not index.isValid():
            return None
        kind, value = self._rows[index.row()]
        if kind == "group":
            if index.column() == 0 and role in (
                Role.DisplayRole, Role.AccessibleTextRole, Role.ToolTipRole
            ):
                return value
            if role == Role.FontRole:
                font = QFont()
                font.setBold(True)
                return font
            if role == Role.BackgroundRole:
                return QGuiApplication.palette().button().color()
            return None
        column = index.column()
        if role == Role.DecorationRole and column == 0:
            key = id(value)
            if key not in self._icons:
                self._icons[key] = artwork.service_icon(value)
            return self._icons[key]
        return _cell_data(role, CONTAINER_COLUMNS[column], value.get(_CONTAINER_KEYS[column]), value, container=True)

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        kind, _value = self._rows[index.row()]
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable if kind == "container" else Qt.ItemFlag.ItemIsEnabled

    def set_containers(self, containers):
        self.beginResetModel()
        self._containers = list(containers)
        self._icons.clear()
        self._rebuild()
        self.endResetModel()

    def set_filter(self, query):
        self.beginResetModel()
        self._query = str(query).casefold().strip()
        self._rebuild()
        self.endResetModel()

    def set_grouped(self, grouped):
        if self.grouped == grouped:
            return
        self.beginResetModel()
        self.grouped = grouped
        self._rebuild()
        self.endResetModel()

    def _rebuild(self):
        groups = {}
        for item in self._containers:
            if self._query:
                searchable = " ".join(str(item.get(key, "")) for key in _CONTAINER_KEYS)
                if self._query not in searchable.casefold():
                    continue
            groups.setdefault(item.get("State", "unknown"), []).append(item)
        rows = []
        states = sorted(groups, key=lambda state: STATE_ORDER.index(state) if state in STATE_ORDER else len(STATE_ORDER))
        for state in states:
            items = sorted(groups[state], key=lambda item: str(item.get("Names", "")).casefold())
            if self.grouped:
                rows.append(("group", f"{state.title()}  ·  {len(items)}"))
            rows.extend(("container", item) for item in items)
        self._rows = rows

    def record_at(self, row):
        if not 0 <= row < len(self._rows):
            return None
        kind, value = self._rows[row]
        return value if kind == "container" else None


class RecordModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.records = []
        self.columns = RESOURCE_COLUMNS
        self._titles = {}

    def set_resource_kind(self, kind):
        titles = _RESOURCE_TITLES[kind]
        if self._titles == titles:
            return
        self.beginResetModel()
        self._titles = titles
        self.columns = tuple(titles)
        self.endResetModel()

    def set_records(self, records, columns=RESOURCE_COLUMNS):
        self.beginResetModel()
        self.records = list(records)
        if columns != RESOURCE_COLUMNS:
            self._titles = {}
        self.columns = tuple(self._titles or columns)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.records)

    def columnCount(self, parent=QModelIndex()):
        return len(self.columns)

    def headerData(self, section, orientation, role=Role.DisplayRole):
        if orientation != Qt.Orientation.Horizontal or not 0 <= section < len(self.columns):
            return None
        key = self.columns[section]
        title = self._titles.get(key, key)
        if role == Role.DisplayRole:
            return title
        if role == Role.TextAlignmentRole and self._titles:
            return _RIGHT if title == "Size" else _LEFT
        return None

    def data(self, index, role=Role.DisplayRole):
        if not index.isValid():
            return None
        record = self.records[index.row()]
        column = self.columns[index.column()]
        return _cell_data(role, column, record.get(column, ""), record, title=self._titles.get(column))
