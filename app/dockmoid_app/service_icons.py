import json
import os
import re
import stat
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from PySide6.QtCore import (
    QBuffer,
    QIODevice,
    QSettings,
    Qt,
    QStandardPaths,
    QXmlStreamReader,
)
from PySide6.QtGui import (
    QGuiApplication,
    QIcon,
    QImage,
    QImageReader,
    QPainter,
    QPixmap,
)

from . import artwork
from .engine import Engine, validate_connection
from .icon_sources import Icon

_MAX_BYTES = 5 * 1024 * 1024
_FILE = re.compile(r"[A-Za-z0-9._-]+\.(svg|png|webp)", re.IGNORECASE | re.ASCII)


def _invalid_number(value):
    raise ValueError("Invalid JSON number.")


def _name(record):
    names = record.get("Names") or record.get("Name") or ""
    if isinstance(names, (list, tuple)):
        names = names[0]
    return str(names).partition(",")[0].strip().lstrip("/")


def _data_home():
    return Path(
        QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.GenericDataLocation
        )
    )


@contextmanager
def _custom_directory(create=False):
    root = _data_home()
    if create:
        root.mkdir(parents=True, exist_ok=True)
    flags = os.O_RDONLY | os.O_DIRECTORY
    directory = os.open(root, flags)
    try:
        for part in ("dockmoid", "icons", "custom"):
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=directory)
                except FileExistsError:
                    pass
            child = os.open(part, flags | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        yield directory
    finally:
        os.close(directory)


_STATIC_SVG = frozenset(
    "svg g defs title desc path rect circle ellipse line polyline polygon use symbol "
    "lineargradient radialgradient stop clippath mask style".split()
)
_FRAGMENT = re.compile(r"#[\w.:-]+")
_LOCAL_PAINT = re.compile(r"url\(\s*([\x27\x22]?)#[\w.:-]+\1\s*\)", re.I)


def _validate_paint(value):
    if re.search(
        r"@|\\|/\*|url\s*\(|image(?:-set)?\s*\(", _LOCAL_PAINT.sub("", value), re.I
    ):
        raise ValueError("Unsupported SVG resource.")


def _validate_svg(buffer, *, bundled, download):
    rasterize = False
    xml = QXmlStreamReader(buffer)
    tokens = QXmlStreamReader.TokenType
    root = False
    while not xml.atEnd():
        token = xml.readNext()
        if token in (tokens.DTD, tokens.ProcessingInstruction):
            raise ValueError("Unsupported SVG declaration.")
        if token != tokens.StartElement:
            continue
        name = xml.name().lower()
        if not root and name != "svg":
            raise ValueError("Expected an SVG image.")
        root = True
        if download and name not in _STATIC_SVG:
            raise ValueError("Unsupported SVG element.")
        if bundled and name in ("foreignobject", "filter"):
            rasterize = True
        elif name in ("image", "feimage", "script", "foreignobject", "filter"):
            raise ValueError("Unsupported SVG content.")
        for attr in xml.attributes():
            if attr.name().lower() == "href" and not attr.value().startswith("#"):
                raise ValueError("External SVG reference.")
            if download:
                key, value = attr.name().lower(), attr.value()
                if (
                    key in ("base", "src")
                    or key.startswith("on")
                    or (key == "href" and not _FRAGMENT.fullmatch(value))
                ):
                    raise ValueError("Unsupported SVG attribute.")
                _validate_paint(value)
        if download and name == "style":
            parts = []
            while xml.readNext() != tokens.EndElement:
                if xml.tokenType() != tokens.Characters:
                    raise ValueError("Unsupported SVG stylesheet content.")
                parts.append(xml.text())
            _validate_paint("".join(parts))
    if xml.hasError() or not root:
        raise ValueError("Invalid SVG document.")
    buffer.seek(0)
    return rasterize


def _load(path, directory=None):
    fmt = Path(path).suffix.lower()[1:]
    if fmt not in ("png", "webp", "svg"):
        raise ValueError("Choose a local PNG, WebP or SVG image.")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_BYTES:
            raise ValueError("Choose a regular image file up to 5 MiB.")
        data = source.read(_MAX_BYTES + 1)
    bundled = directory is None and path == artwork._SERVICES.get(Path(path).stem)
    return _decode(data, fmt, bundled=bundled)


def _download(data, url):
    if (
        not isinstance(data, bytes)
        or not isinstance(url, str)
        or re.search(r"[\s\x00-\x1f\\]", url)
    ):
        raise ValueError("Invalid icon download.")
    location = urlsplit(url)
    if (
        location.scheme != "https"
        or not location.hostname
        or location.username is not None
        or location.port == 0
    ):
        raise ValueError("Expected an HTTPS icon URL without credentials.")
    fmt = Path(location.path).suffix.lower()[1:]
    if fmt not in ("png", "webp", "svg"):
        raise ValueError("Expected a PNG, WebP or SVG URL.")
    return _decode(data, fmt, download=True)


def preview_download(data: bytes, url: str) -> QIcon:
    _, image, _ = _download(data, url)
    return _image_icon(image, True)


def _decode(data, fmt, *, bundled=False, download=False):
    if not data or len(data) > _MAX_BYTES:
        raise ValueError("Invalid image size.")
    if fmt == "png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Invalid PNG signature.")
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    rasterize = False
    if fmt == "svg":
        rasterize = _validate_svg(buffer, bundled=bundled, download=download)
    reader = QImageReader(buffer, fmt.encode())
    reader.setAutoDetectImageFormat(False)
    size = reader.size()
    if size.isEmpty() or max(size.width(), size.height()) > 4096:
        raise ValueError("Invalid image or dimensions over 4096 pixels.")
    image = reader.read()
    if image.isNull():
        raise ValueError("Could not decode icon.")
    if rasterize or download:
        return _encode_png(image), image, "png"
    return data, image, fmt


def _encode_png(image: QImage) -> bytes:
    encoded = QBuffer()
    encoded.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(encoded, "PNG") or encoded.size() > _MAX_BYTES:
        raise ValueError("Could not convert icon to PNG.")
    return bytes(encoded.data())


def _image_icon(image, original):
    pixmap = QPixmap.fromImage(image)
    if not original and not pixmap.isNull():
        with QPainter(pixmap) as painter:
            painter.setCompositionMode(
                QPainter.CompositionMode.CompositionMode_SourceIn
            )
            painter.fillRect(
                pixmap.rect(), QGuiApplication.palette().windowText().color()
            )
    return QIcon(pixmap)


def _rule(text, record):
    if not isinstance(text, str):
        return None
    fields = (_name(record), record.get("Image") or "", record.get("Service") or "")
    haystack = " ".join(map(str, fields)).lower()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        pattern, _, icon = line.partition("=")
        pattern = pattern.strip().lower()
        if pattern and pattern in haystack:
            return icon.strip().lower()
    return None


def _library_paths(configured):
    home = Path.home()
    base = _data_home() / "dockmoid"
    dashboard = base / "dashboard-icons/svg"
    legacy = base / "icons/svg"
    if isinstance(configured, str) and (folder := configured.strip()):
        if folder == "~" or folder.startswith("~/"):
            folder = str(Path(folder).expanduser())
        path = Path(folder)
        if path == legacy:
            yield dashboard
        if path.is_absolute() and ".." not in path.parts:
            yield path
        return
    yield dashboard
    yield base / "icons/selfhst/svg"
    yield legacy
    yield base / "icons"
    yield home / "Pictures/selfhst"
    yield home / "pictures/selfhst"


def _listing(folder):
    files = {}
    formats = [".svg", ".webp", ".png"]
    for path in folder.iterdir():
        suffix = path.suffix.lower()
        if suffix not in formats or path.is_symlink() or not path.is_file():
            continue
        name = path.stem.lower()
        variant = 0
        if name.endswith(("-light", "-dark")):
            variant = 1 if name.endswith("-light") else 2
            name = name.rsplit("-", 1)[0]
        rank = (variant, formats.index(suffix), path)
        if name not in files or rank < files[name]:
            files[name] = rank
    return {name: item[-1] for name, item in files.items()}


@dataclass(frozen=True, slots=True)
class PreparedIcon:
    icon: Icon | Path
    data: bytes = field(default=b"", repr=False)
    png: bytes = field(init=False, repr=False)
    image: QImage = field(init=False, repr=False)
    preview: QImage = field(init=False, repr=False)

    def __post_init__(self):
        icon = self.icon
        if isinstance(icon, Path):
            if not icon.is_absolute() or self.data:
                raise ValueError("Expected a local icon path.")
            _, image, _ = _load(icon)
            png = _encode_png(image)
        elif (
            not isinstance(icon, Icon)
            or not all(
                isinstance(v, str) for v in (icon.source, icon.name, icon.license)
            )
            or not icon.source.strip()
        ):
            raise ValueError("Invalid icon metadata.")
        else:
            png, image, _ = _download(self.data, icon.url)
        object.__setattr__(self, "image", QImage(image))
        if max(image.width(), image.height()) > 64:
            image = image.scaled(
                64,
                64,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        object.__setattr__(self, "png", png)
        object.__setattr__(self, "preview", image)


class ServiceIcons:
    def __init__(self, settings: QSettings, engine: Engine):
        self._listing = None
        self.settings = settings
        self.endpoint = engine.name or "docker"
        podman = self.endpoint.endswith("podman")
        target = validate_connection(engine.connection if podman else engine.context)
        if target:
            self.endpoint += (" --connection " if podman else " --context ") + target

    def _keys(self, record):
        project, service = record.get("Project"), record.get("Service")
        if project and service:
            yield f"{self.endpoint}|service:{project}/{service}"
        if name := _name(record):
            yield f"{self.endpoint}|name:{name}"
        if key := self._image_key(record):
            yield key

    def _image_key(self, record):
        image = record.get("Image")
        return f"{self.endpoint}|image:{image}" if image else None

    def _entries(self):
        raw = self.settings.value("custom_icon_files", "{}")
        try:
            entries = json.loads(
                "{}" if raw == "" else raw, parse_constant=_invalid_number
            )
        except (TypeError, ValueError, RecursionError):
            return None
        return entries if isinstance(entries, dict) else None

    def _save(self, entries):
        previous = self.settings.value("custom_icon_files")
        value = json.dumps(entries, allow_nan=False)
        try:
            self.settings.setValue("custom_icon_files", value)
            self.settings.sync()
            if self.settings.status() != QSettings.Status.NoError:
                raise OSError("Could not save icon settings.")
        except Exception:
            if previous is None:
                self.settings.remove("custom_icon_files")
            else:
                self.settings.setValue("custom_icon_files", previous)
            self.settings.sync()
            raise

    def choose(self, record, path, original=True) -> QIcon:
        if not isinstance(path, (str, Path)) or re.match(
            r"^[a-zA-Z][a-zA-Z0-9+.-]*:", str(path)
        ):
            raise ValueError("Choose a local image path.")
        path = Path(path)
        data, image, fmt = _load(path)
        self._store(record, data, fmt, original, _name(record))
        return _image_icon(image, original)

    def choose_download(
        self,
        record,
        data: bytes,
        *,
        url: str,
        source: str,
        label: str,
        license: str = "",
        original=True,
    ) -> None:
        icon = Icon(source, label, url, license)
        self.choose_prepared(record, PreparedIcon(icon, data), original=original)

    def choose_prepared(
        self, record, prepared: PreparedIcon, *, original=True
    ) -> QIcon:
        if not isinstance(prepared, PreparedIcon):
            raise ValueError("Expected a validated icon.")
        icon = prepared.icon
        if isinstance(icon, Path):
            self._store(record, prepared.png, "png", original, _name(record))
        else:
            origin = {
                "provider": icon.source,
                "source": icon.url,
                "license": icon.license,
            }
            self._store(record, prepared.png, "png", original, icon.name, origin)
        return _image_icon(prepared.image, original)

    def apply_choice(self, rows, record, replacement):
        key = next(self._keys(record))

        def update(row):
            for candidate in self._keys(row):
                if candidate == key:
                    return dict(row, _service_icon=replacement, _service_icon_key=key)
                if candidate == row.get("_service_icon_key"):
                    break
            return row

        return [update(row) for row in rows]

    def _store(self, record, data, fmt, original, label, origin=None):
        entries = self._entries()
        if entries is None:
            raise ValueError("Invalid custom icon settings.")
        key = next(self._keys(record), None)
        if not key or not (
            _name(record) or (record.get("Project") and record.get("Service"))
        ):
            raise ValueError("Missing container name or Compose service.")
        filename = f"icon-{uuid4().hex}.{fmt}"
        files = {filename: data}
        if origin:
            files[filename + ".source.json"] = json.dumps(origin).encode()
        entries[key] = {
            "file": filename,
            "original": bool(original),
            "label": label or key,
            **(origin or {}),
        }
        with _custom_directory(create=True) as directory, ExitStack() as rollback:
            for name, payload in files.items():
                fd = os.open(
                    name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory
                )
                rollback.callback(os.unlink, name, dir_fd=directory)
                with os.fdopen(fd, "wb") as output:
                    output.write(payload)
            self._save(entries)
            rollback.pop_all()

    def reset(self, record) -> set[str]:
        entries = self._entries()
        if entries and (keys := entries.keys() & set(self._keys(record))):
            for key in keys:
                del entries[key]
            self._save(entries)
            return keys
        return set()

    def apply_reset(self, rows, removed):
        return [
            self.decorate(row) if row.get("_service_icon_key") in removed else row
            for row in rows
        ]

    def _custom(self, record):
        entries = self._entries() or {}
        for key in self._keys(record):
            entry = entries.get(key)
            filename = entry.get("file") if isinstance(entry, dict) else None
            if not isinstance(filename, str) or not _FILE.fullmatch(filename):
                continue
            try:
                with _custom_directory() as directory:
                    _, image, _ = _load(filename, directory)
            except (OSError, ValueError):
                continue
            return key, _image_icon(image, entry.get("original") is True)
        return None

    def has_mapping(self, record) -> bool:
        entries = self._entries() or {}
        return any(key in entries for key in self._keys(record))

    def shared_image_mapping(self, record) -> bool:
        return self._image_key(record) in (self._entries() or {})

    def has_custom(self, record):
        return self._custom(record) is not None

    def resolve(self, record):
        return artwork.service_icon(self.decorate(record))

    def _library(self):
        for folder in _library_paths(self.settings.value("icon_directory", "")):
            try:
                if folder.resolve() != folder:
                    continue
                info = folder.stat()
                stamp = (folder, info.st_ino, info.st_mtime_ns)
                if not self._listing or self._listing[0] != stamp:
                    self._listing = stamp, _listing(folder)
                if self._listing[1]:
                    return self._listing[1]
            except (OSError, ValueError, RuntimeError):
                continue
        return {}

    def _library_icon(self, record):
        rule = _rule(self.settings.value("custom_icons", ""), record)
        if rule == "":
            return QIcon()
        services = self._library()
        if rule is not None:
            path = services.get(rule)
            if path is None:
                return artwork.bundled_service_icon(rule)
        else:
            path = artwork.service_path(record, services) if services else None
            if path is None:
                return None
        try:
            _, image, _ = _load(path)
            return QIcon(QPixmap.fromImage(image))
        except (OSError, ValueError):
            return None

    def decorate(self, record):
        result = dict(record)
        result.pop("_service_icon", None)
        result.pop("_service_icon_key", None)
        if custom := self._custom(record):
            result["_service_icon_key"], icon = custom
        else:
            icon = self._library_icon(record)
        if icon is not None:
            result["_service_icon"] = icon
        return result
