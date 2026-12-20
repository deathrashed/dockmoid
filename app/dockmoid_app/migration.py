import re
from pathlib import Path

from PySide6.QtCore import QSettings

from .engine import validate_connection


VIEW_MODES = {"0": "list", "1": "table", "2": "groups", "3": "grid"}
DETAIL_KEYS = {"table": "defaultTableDetailLevel", "grid": "defaultGridDetailLevel"}


def map_widget_settings(values):
    source = dict(values)
    result = {}
    if source.get("engineCommand", "").strip() in {"docker", "podman"}:
        result["engine"] = source["engineCommand"].strip()
    if connection := validate_connection(source.get("activeContext", "")):
        result["connection"] = connection
    try:
        interval = int(source.get("updateInterval", ""))
    except (TypeError, ValueError):
        interval = 0
    if 1 <= interval <= 600:
        result["poll_seconds"] = interval
    read_only = str(source.get("readOnly", "")).strip().lower()
    if read_only in ("true", "false", "1", "0"):
        result["read_only"] = read_only in ("true", "1")
    view = VIEW_MODES.get(str(source.get("defaultViewMode", "")).strip())
    if view:
        result["view_mode"] = view
    detail_key = DETAIL_KEYS.get(view, "defaultDetailLevel")
    detail = str(source.get(detail_key, source.get("defaultDetailLevel", ""))).strip()
    if detail in ("0", "1", "2", "3"):
        result["detail_level"] = int(detail)
    for old, new in (
        ("customIcons", "custom_icons"),
        ("customIconFiles", "custom_icon_files"),
        ("serviceIconDirectory", "icon_directory"),
        ("deploymentDirectory", "compose_directory"),
        ("deploymentStorageDirectory", "compose_storage_directory"),
    ):
        if source.get(old) not in (None, ""):
            result[new] = source[old]
    return result


KCONFIG_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "s": " ", "\\": "\\"}


def _settings_entries(path):
    group = ()
    nested = False
    with Path(path).open(encoding="utf-8-sig") as stream:
        for raw in stream:
            line = raw.strip()
            if line.startswith("["):
                group = tuple(line[1:-1].split("][")) if line.endswith("]") else ()
                nested = nested or len(group) > 1
            elif len(group) >= 4 and not line.startswith("#"):
                name, separator, value = line.partition("=")
                if separator:
                    decoded = re.sub(r"\\([nrts\\])", lambda match: KCONFIG_ESCAPES[match[1]], value.strip())
                    yield (*group, name.strip()), decoded
    if not nested:
        settings = QSettings(str(path), QSettings.Format.IniFormat)
        for key in settings.allKeys():
            yield tuple(key.split("/")), settings.value(key)


def read_widget_settings(path):
    plugins = {}
    configurations = {}
    for parts, value in _settings_entries(path):
        if len(parts) < 5 or parts[0] != "Containments" or parts[2] != "Applets":
            continue
        applet = parts[:4]
        if parts[4:] == ("plugin",):
            plugins[applet] = value
        elif parts[4] == "Configuration":
            configurations.setdefault(applet, {})[parts[-1]] = value

    matches = [applet for applet, plugin in plugins.items() if plugin == "com.github.deathrashed.dockmoid"]
    if len(matches) > 1:
        raise ValueError("Multiple Dockmoid applets found. Choose a file containing a single Dockmoid applet.")
    if not matches:
        return {}
    return map_widget_settings(configurations.get(matches[0], {}))
