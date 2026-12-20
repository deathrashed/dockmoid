from dataclasses import dataclass
from ipaddress import ip_address
import json
import re
from urllib.parse import urlsplit


CONTAINER_ID = re.compile(r"^[0-9a-fA-F]{3,128}$")
RESOURCE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@/-]{0,255}$")
STATE_ORDER = ("running", "restarting", "paused", "created", "exited", "dead")


def validate_connection(value: str) -> str:
    value = value.strip()
    try:
        uri = urlsplit(value)
    except ValueError:
        raise ValueError("Invalid connection URI") from None
    if uri.password is not None:
        raise ValueError("Connection URIs must not contain passwords")
    return value


@dataclass(frozen=True)
class Engine:
    name: str = "docker"
    connection: str = ""
    context: str = ""

    def argv(self, arguments):
        prefix = [self.name]
        if self.name == "docker" and (context := validate_connection(self.context)):
            prefix.extend(("--context", context))
        elif self.name == "podman" and (connection := validate_connection(self.connection)):
            option = "--url" if urlsplit(connection).scheme else "--connection"
            prefix.extend((option, connection))
        return [*prefix, *arguments]


def parse_records(output, *, require_array=False):
    text = output.decode("utf-8").strip()
    if not text and not require_array:
        return []
    if require_array or text.startswith("["):
        records = json.loads(text)
    else:
        records = [json.loads(line) for line in text.split("\n") if line.strip()]
    if not isinstance(records, list) or not all(isinstance(row, dict) and row for row in records):
        raise ValueError("Invalid inventory response")
    for record in records:
        if "name" in record:
            record.setdefault("Name", record["name"])
        if "driver" in record:
            record.setdefault("Driver", record["driver"])
        if "id" in record and "Id" not in record:
            record.setdefault("ID", record["id"])
    return records


def _compose_names(labels):
    if isinstance(labels, str):
        labels = dict(part.strip().split("=", 1) for part in labels.split(",") if "=" in part)
    if not isinstance(labels, dict):
        return "", ""

    def name(field):
        for prefix in ("com.docker.compose", "io.podman.compose"):
            value = labels.get(f"{prefix}.{field}")
            if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.][A-Za-z0-9_.-]*", value.strip()):
                return value.strip()
        return ""

    return name("project"), name("service")


def _display_list(value):
    if isinstance(value, list):
        return ", ".join(part.strip() for part in value if isinstance(part, str) and part.strip())
    return value.strip() if isinstance(value, str) else ""


def _port_span(start, count):
    if type(start) is not int or not 1 <= start <= 65536 - count:
        return ""
    return str(start) if count == 1 else f"{start}-{start + count - 1}"


def _display_ports(value):
    if not isinstance(value, list):
        return _display_list(value)
    ports = []
    for entry in value:
        if isinstance(entry, str):
            ports.append(entry)
            continue
        if not isinstance(entry, dict):
            continue
        count = entry.get("range", entry.get("Range", 1))
        if type(count) is not int or count < 0:
            continue
        count = count or 1
        target = _port_span(entry.get("container_port", entry.get("ContainerPort")), count)
        host_port = entry.get("host_port", entry.get("HostPort", 0))
        protocol = entry.get("protocol", entry.get("Protocol"))
        if not target or type(host_port) is not int:
            continue
        if protocol in (None, ""):
            protocol = "tcp"
        protocols = protocol.split(",") if isinstance(protocol, str) else []
        if not protocols or not all(p in ("tcp", "udp", "sctp") for p in protocols):
            continue
        prefix = ""
        if host_port:
            published = _port_span(host_port, count)
            host = entry.get("host_ip", entry.get("HostIP", ""))
            if not published or not isinstance(host, str):
                continue
            try:
                address = ip_address(host or "0.0.0.0")
            except ValueError:
                continue
            binding = f"[{address}]" if address.version == 6 else str(address)
            prefix = f"{binding}:{published}->"
        ports.extend(f"{prefix}{target}/{p}" for p in protocols)
    return _display_list(ports)


def _health(item):
    explicit = item.get("HealthStatus") or item.get("Health")
    if isinstance(explicit, str) and explicit.lower() in ("healthy", "unhealthy", "starting", "none"):
        return explicit.lower()
    status = item.get("Status")
    match = re.search(r"\((?:health: )?(healthy|unhealthy|starting)\)", status, re.I) if isinstance(status, str) else None
    return match[1].lower() if match else "none"


def parse_containers(output, *, engine=None):
    rows = []
    identifiers = set()
    for item in parse_records(output, require_array=engine == "podman"):
        identifier = item.get("ID", item.get("Id", item.get("ContainerID", "")))
        project, service = _compose_names(item.get("Labels"))
        names = item.get("Names", item.get("Name", ""))
        if engine is not None:
            if not isinstance(identifier, str) or not CONTAINER_ID.fullmatch(identifier) or identifier in identifiers:
                raise ValueError("Invalid or duplicate container ID")
            identifiers.add(identifier)
            state = item.get("State")
            if not isinstance(state, str) or not state.strip() or not _display_list(names):
                raise ValueError("Missing container name or state")
            if not isinstance(item.get("Image", ""), str):
                raise ValueError("Invalid container image")
            for field in ("Networks", "Mounts", "Names"):
                value = item.get(field)
                if value is None or isinstance(value, str):
                    continue
                if not isinstance(value, list) or not all(isinstance(part, str) for part in value):
                    raise ValueError("Invalid container references")
        if isinstance(names, list):
            names = ", ".join(str(name) for name in names)
        state = str(item.get("State", item.get("Status", "unknown"))).lower()
        if state == "configured":
            state = "created"
        rows.append({
            "ID": str(identifier),
            "Names": str(names),
            "Image": str(item.get("Image", "")),
            "State": state,
            "Status": str(item.get("Status", state)),
            "Ports": _display_ports(item.get("Ports")),
            "Project": project,
            "Service": service,
            "Networks": _display_list(item.get("Networks")),
            "Mounts": _display_list(item.get("Mounts")),
            "Health": _health(item),
        })
        if engine is not None:
            for field in ("Networks", "Mounts"):
                if item.get(field) is None:
                    rows[-1].pop(field)
    return sorted(rows, key=lambda row: (STATE_ORDER.index(row["State"]) if row["State"] in STATE_ORDER else len(STATE_ORDER), row["Names"].casefold()))


def list_command(engine):
    if engine.name == "podman":
        return engine.argv(["ps", "-a", "--no-trunc", "--format", "json"])
    return engine.argv(["ps", "-a", "--no-trunc", "--format", "{{json .}}"])


def available_actions(container, busy=False):
    state = str(container.get("State", "")).lower()
    running = state == "running"
    can_start = state in {"created", "exited", "stopped"}
    can_stop = running or state == "restarting"
    result = {}
    for action in ("start", "stop", "restart", "pause", "unpause", "kill"):
        if busy:
            result[action] = (False, "Another operation is in progress")
        elif action == "start":
            reason = "Container is dead" if state == "dead" else "Container is already running"
            result[action] = (can_start, "" if can_start else reason)
        elif action == "stop":
            result[action] = (can_stop, "" if can_stop else "Container is not running")
        elif action in ("restart", "pause", "kill"):
            result[action] = (running, "Container is not running" if not running else "")
        else:
            can_unpause = state == "paused"
            result[action] = (can_unpause, "Container is not paused" if not can_unpause else "")
    return result


def resource_commands(engine, resource, identifier):
    if resource not in {"image", "volume", "network"} or not RESOURCE_ID.fullmatch(str(identifier)):
        raise ValueError("Unsupported resource or unsafe identifier")
    if resource == "image":
        return engine.argv(["image", "rm", identifier])
    return engine.argv([resource, "rm", identifier])


def action_command(engine, action, identifier):
    if action not in {"start", "stop", "restart", "pause", "unpause", "kill", "rm"} or not CONTAINER_ID.fullmatch(str(identifier)):
        raise ValueError("Unsupported action or unsafe container identifier")
    return engine.argv([action, identifier])


def resource_list_command(engine, resource):
    commands = {
        "image": ["images", "--no-trunc", "--format", "{{json .}}"],
        "volume": ["volume", "ls", "--format", "{{json .}}"],
        "network": ["network", "ls", "--format", "{{json .}}"],
    }
    if engine.name == "podman":
        commands["image"] = ["images", "--no-trunc", "--format", "json"]
        commands["volume"] = ["volume", "ls", "--format", "json"]
        commands["network"] = ["network", "ls", "--format", "json"]
    if resource not in commands:
        raise ValueError("Unsupported resource")
    return engine.argv(commands[resource])
