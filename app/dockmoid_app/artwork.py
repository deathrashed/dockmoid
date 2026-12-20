import re
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import QApplication, QStyle

_PACKAGE = Path(__file__).resolve().parent
_ASSETS = _PACKAGE / "contents/assets"
if not _ASSETS.is_dir() and (_PACKAGE.parent / "pyproject.toml").is_file():
    _ASSETS = _PACKAGE.parents[1] / "contents/assets"
BRAND_PATH = _ASSETS.parent / "icons/dockmoid.png"
_SERVICES = {path.stem: path for path in (_ASSETS / "library").glob("*.svg")}
_ALIASES = {stem.replace("-", ""): stem for stem in _SERVICES}
_ALIASES.update(
    {
        "jc21": "nginx-proxy-manager",
        "postgres": "postgresql",
        "mongo": "mongodb",
        "apache-couchdb": "couchdb",
        "couchdb": "apache-couchdb",
        "pgadmin4": "pgadmin",
        "eclipse-mosquitto": "mosquitto",
    }
)
_NOISE = {
    "docker",
    "docker.io",
    "ghcr.io",
    "lscr.io",
    "quay.io",
    "gcr.io",
    "registry",
    "library",
    "linuxserver",
    "hotio",
    "latest",
    "release",
}
_SUFFIX = re.compile(
    r"-(ce|ee|ngx|server|app|web|webui|ui|gui|docker|nox|oss|community|latest)$"
)


@lru_cache(maxsize=256)
def _icon(path: Path) -> QIcon:
    return QIcon(str(path)) if path.is_file() else QIcon()


def brand_icon() -> QIcon:
    icon = _icon(BRAND_PATH)
    if icon.isNull():
        return QApplication.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
    return QIcon(icon)


def glyph(name: str, color: QColor) -> QIcon:
    folder = _ASSETS / "lucide"
    if not re.fullmatch(r"[a-z0-9-]+", name) or _icon(folder / f"{name}.svg").isNull():
        name = "circle-question-mark"
    path = folder / f"{name}.svg"
    if _icon(path).isNull():
        return brand_icon()
    return QIcon(_tinted(path, color.rgba()))


@lru_cache(maxsize=256)
def _tinted(path: Path, rgba: int) -> QIcon:
    source = _icon(path)
    result = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 96):
        pixmap = source.pixmap(size, size)
        with QPainter(pixmap) as painter:
            painter.setCompositionMode(
                QPainter.CompositionMode.CompositionMode_SourceIn
            )
            painter.fillRect(pixmap.rect(), QColor.fromRgba(rgba))
        result.addPixmap(pixmap)
    return result


def _match(candidates: list[str], services: Mapping[str, Path]) -> Path | None:
    for name in candidates:
        normalized = name.replace("_", "-")
        for key in (
            name,
            normalized,
            _SUFFIX.sub("", normalized),
            re.sub(r"[-_.]", "", name),
        ):
            path = services.get(key) or services.get(_ALIASES.get(key, ""))
            if path:
                return path
    for name in candidates:
        for cut in (1, 2):
            if len(name) - cut >= 4 and name[:-cut] in services:
                return services[name[:-cut]]
    for name in candidates:
        for word in re.split(r"[-_.]", name):
            if len(word) >= 4 and word in services:
                return services[word]
    return None


def service_path(
    record: Mapping[str, object], services: Mapping[str, Path]
) -> Path | None:
    names = record.get("Names")
    if not isinstance(names, (list, tuple)):
        names = str(names or "").split(",")
    image = str(record.get("Image") or "").partition("@")[0].split("/")
    image[-1] = image[-1].partition(":")[0]
    if re.fullmatch(r"[0-9a-fA-F]{12,64}", image[-1]):
        image.pop()
    fields = [*names, record.get("Service"), *reversed(image)]
    keys = (str(value or "").strip().lstrip("/").lower() for value in fields)
    return _match([key for key in keys if key and key not in _NOISE], services)


def bundled_service_icon(stem: str) -> QIcon | None:
    path = _SERVICES.get(stem)
    return QIcon(_icon(path)) if path else None


def service_icon(record: Mapping[str, object]) -> QIcon:
    override = record.get("_service_icon")
    if isinstance(override, QIcon):
        return QIcon(override)
    path = service_path(record, _SERVICES)
    if path and not _icon(path).isNull():
        return QIcon(_icon(path))
    return brand_icon()
