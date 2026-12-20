import re


SERVICE_NAME = re.compile(r"[a-zA-Z0-9_.][a-zA-Z0-9_.-]*")


def _compose_path(path):
    value = str(path).strip()
    if not value or "\x00" in value:
        raise ValueError("Choose a valid Compose file")
    return value


def _service_name(service):
    name = str(service).strip()
    if not SERVICE_NAME.fullmatch(name):
        raise ValueError("Compose service name contains unsupported characters")
    return name


def compose_config_command(engine, path, service):
    _service_name(service)
    return engine.argv(["compose", "-f", _compose_path(path), "--profile", "*", "config", "--services"])


def compose_up_command(engine, path, service, project=None, *, pull=False):
    name = _service_name(service)
    args = ["compose", "-f", _compose_path(path)]
    if project is not None:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", project):
            raise ValueError("Invalid Compose project name")
        args.extend(("--project-name", project))
    args.extend(("up", "-d", "--no-deps"))
    if pull:
        args.extend(("--pull", "always"))
    elif project is None:
        args.append("--no-recreate")
    return engine.argv([*args, name])


def compose_update_command(engine, path, service, project=None):
    return compose_up_command(engine, path, service, project, pull=True)
