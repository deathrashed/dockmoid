import http.client
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

SOURCES = (
    "theSVG",
    "selfh.st",
    "Dashboard Icons",
    "Lobe Icons",
    "Brands Logo",
    "Detain SVG Logos",
    "SVGL",
)


@dataclass(frozen=True, slots=True)
class Icon:
    source: str
    name: str
    url: str
    license: str = ""


_RAW = "https://raw.githubusercontent.com/"
_SELF = _RAW + "selfhst/icons/main"
_DASH = _RAW + "homarr-labs/dashboard-icons/main"
_LOBE = "https://unpkg.com/@lobehub/icons-static-svg@1.107.0"
_BRANDS = "https://cdn.jsdelivr.net/npm/brands-logo@1.0.3"
_DETAIN = _RAW + "detain/svg-logos/HEAD"
_CATALOGS = {
    "theSVG": "https://thesvg.org/api/icons-full.json",
    "selfh.st": _SELF + "/index.json",
    "Dashboard Icons": _DASH + "/tree.json",
    "Lobe Icons": _LOBE + "/icons/?meta",
    "Brands Logo": _BRANDS + "/assets/logos.json",
    "Detain SVG Logos": _DETAIN + "/svgs.json",
    "SVGL": "https://api.svgl.app/",
}
_STEM = r"[A-Za-z0-9_+-][A-Za-z0-9_.+-]{0,199}"
_FORMAT = rf"/(svg|webp|png)/{_STEM}\.\1"
_ASSETS = {
    "theSVG": re.compile(rf"https://thesvg\.org/icons/{_STEM}/{_STEM}\.svg"),
    "selfh.st": re.compile(re.escape(_SELF) + _FORMAT),
    "Dashboard Icons": re.compile(re.escape(_DASH) + _FORMAT),
    "Lobe Icons": re.compile(re.escape(_LOBE) + rf"/icons/{_STEM}\.svg"),
    "Brands Logo": re.compile(re.escape(_BRANDS) + rf"/logos/{_STEM}\.svg"),
    "Detain SVG Logos": re.compile(re.escape(_DETAIN) + rf"/svg/[a-z0-9]/{_STEM}\.svg"),
    "SVGL": re.compile(rf"https://svgl\.app/library/{_STEM}\.svg"),
}
_MIB = 1024 * 1024
_locks = {source: Lock() for source in SOURCES}
_Entry = tuple[Icon, tuple[str, ...]]
_cache: dict[str, tuple[float, list[_Entry]]] = {}


def _get(url: str, maximum: int) -> bytes:
    parts = urlsplit(url)
    connection = http.client.HTTPSConnection(parts.netloc, timeout=15)
    try:
        path = parts.path + ("?" + parts.query if parts.query else "")
        connection.request("GET", path, headers={"User-Agent": "Mozilla/5.0"})
        response = connection.getresponse()
        if response.status != 200:
            raise OSError(f"HTTP {response.status} from {parts.netloc}")
        size = response.getheader("Content-Length")
        if size is not None and int(size) > maximum:
            raise ValueError("Icon download too large")
        data = response.read(maximum + 1)
        if not data or len(data) > maximum or (size is not None and len(data) != int(size)):
            raise ValueError("Invalid icon download size")
        return data
    finally:
        connection.close()


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _items(value: object) -> list:
    return value if isinstance(value, list) else []


def _records(source: str, data: object) -> Iterator[tuple[Icon, list]]:
    obj = data if isinstance(data, dict) else {}
    if source == "Dashboard Icons":
        seen = set()
        for fmt in ("svg", "webp", "png"):
            for filename in _items(obj.get(fmt)):
                name = _text(filename).removesuffix("." + fmt)
                url = f"{_DASH}/{fmt}/{filename}"
                if name not in seen and _ASSETS[source].fullmatch(url):
                    seen.add(name)
                    yield Icon(source, name, url), []
        return
    if source == "Detain SVG Logos":
        for key, row in obj.items():
            if key and isinstance(row, dict):
                url = f"{_DETAIN}/svg/{key[0].lower()}/{key}.svg"
                yield Icon(source, _text(row.get("name")), url), [key, *_items(row.get("tags"))]
        return
    field = {"Lobe Icons": "files", "Brands Logo": "logos"}.get(source)
    for row in _items(obj.get(field) if field else data):
        if not isinstance(row, dict):
            continue
        title = _text(row.get("title"))
        if source == "theSVG":
            variants = row.get("variants")
            slug = _text(row.get("slug"))
            if slug and isinstance(variants, dict):
                path = _text(variants.get("default"))
                if path.startswith(f"/icons/{slug}/"):
                    icon = Icon(source, title, "https://thesvg.org" + path, _text(row.get("license")))
                    yield icon, [slug, *_items(row.get("aliases"))]
        elif source == "selfh.st":
            ref = _text(row.get("Reference"))
            for label in ("SVG", "WebP", "PNG"):
                if row.get(label) == "Yes":
                    fmt = label.lower()
                    url = f"{_SELF}/{fmt}/{ref}.{fmt}"
                    yield Icon(source, _text(row.get("Name")), url), [ref, row.get("Tags")]
                    break
        elif source == "Lobe Icons":
            path = _text(row.get("path"))
            yield Icon(source, path.removeprefix("/icons/").removesuffix(".svg"), _LOBE + path), []
        elif source == "Brands Logo":
            name = _text(row.get("n"))
            yield Icon(source, name, f"{_BRANDS}/logos/{name}.svg"), []
        elif source == "SVGL":
            route = row.get("route")
            if isinstance(route, dict):
                route = route.get("light") or route.get("dark")
            category = row.get("category")
            yield Icon(source, title, _text(route)), _items(category) or [category]


def _catalog(source: str) -> list[_Entry]:
    with _locks[source]:
        cached = _cache.get(source)
        if cached and monotonic() < cached[0]:
            return cached[1]
        maximum = 32 if source == "Detain SVG Logos" else 8
        data = json.loads(_get(_CATALOGS[source], maximum * _MIB))
        entries = []
        for icon, aliases in _records(source, data):
            if icon.name and _ASSETS[source].fullmatch(icon.url):
                terms = (icon.name, *aliases)
                keys = tuple(dict.fromkeys(t.casefold() for t in terms if isinstance(t, str) and t))
                entries.append((icon, keys))
                if len(entries) > 200_000:
                    raise ValueError(f"Oversized {source} catalog")
        if not entries:
            raise ValueError(f"Invalid {source} catalog")
        _cache[source] = (monotonic() + 3600, entries)
        return entries


def search(source: str, query: str, limit: int = 60) -> list[Icon]:
    if source not in _CATALOGS:
        raise ValueError("Unknown icon source")
    if limit <= 0:
        return []
    needle = query.strip().casefold()
    exact, prefix, partial = [], [], []
    for icon, keys in _catalog(source):
        if not needle or needle in keys:
            exact.append(icon)
            if len(exact) == limit:
                break
        elif len(prefix) < limit and any(key.startswith(needle) for key in keys):
            prefix.append(icon)
        elif len(partial) < limit and any(needle in key for key in keys):
            partial.append(icon)
    return (exact + prefix + partial)[:limit]


class _SvgBuilder(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("Unsupported SVG declaration")

    def pi(self, target, text=None):
        raise ValueError("Unsupported SVG processing instruction")


_UNSAFE_ELEMENTS = {
    "image", "feimage", "script", "foreignobject", "iframe", "object", "embed",
    "audio", "video", "set", "discard", "handler", "link", "font-face-uri",
}
_LOCAL_URL = re.compile(r"url\(\s*#[\w.:-]+\s*\)", re.IGNORECASE)


def _check_css(value: str) -> None:
    if any(char in value for char in ("\\", "@", "/*")):
        raise ValueError("Unsupported SVG style")
    if re.search(r"(?:url|image|image-set|src)\s*\(", _LOCAL_URL.sub("", value), re.I):
        raise ValueError("External SVG resource")


def _validate_svg(data: bytes) -> None:
    try:
        root = ET.fromstring(data, parser=ET.XMLParser(target=_SvgBuilder()))
    except (ET.ParseError, LookupError) as exc:
        raise ValueError("Invalid SVG document") from exc
    if root.tag not in ("svg", "{http://www.w3.org/2000/svg}svg"):
        raise ValueError("Expected SVG document")
    for element in root.iter():
        tag = element.tag.rpartition("}")[2].lower()
        if tag in _UNSAFE_ELEMENTS or tag.startswith("animate"):
            raise ValueError("Unsupported SVG element")
        if tag == "style":
            _check_css("".join(element.itertext()))
        for key, value in element.attrib.items():
            attr = key.rpartition("}")[2].lower()
            if attr.startswith("on") or attr in ("src", "base"):
                raise ValueError("Unsupported SVG attribute")
            if attr == "href" and not re.fullmatch(r"#[\w.:-]+", value):
                raise ValueError("External SVG reference")
            _check_css(value)


def fetch_icon(icon: Icon) -> bytes:
    if icon.source not in _ASSETS or not _ASSETS[icon.source].fullmatch(icon.url):
        raise ValueError("Invalid icon URL for source")
    data = _get(icon.url, 5 * _MIB)
    if icon.url.endswith(".svg"):
        _validate_svg(data)
    elif icon.url.endswith(".png"):
        if not data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") or not data.endswith(b"IEND\xaeB`\x82"):
            raise ValueError("Invalid PNG")
    elif not (
        data.startswith(b"RIFF")
        and data[8:16] in (b"WEBPVP8 ", b"WEBPVP8L", b"WEBPVP8X")
        and int.from_bytes(data[4:8], "little") == len(data) - 8
    ):
        raise ValueError("Invalid WebP")
    return data
