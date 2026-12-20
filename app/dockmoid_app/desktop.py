import sys
from pathlib import Path

from .artwork import BRAND_PATH

DESKTOP_ID = "dockmoid"


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")


def desktop_entry() -> str:
    executable = sys.executable.replace("%", "%%")
    for char in '\\"`$':
        executable = executable.replace(char, "\\" + char)
    package = Path(__file__).resolve().parent
    entry = (
        "[Desktop Entry]\nType=Application\nName=Dockmoid\nCategories=System;\n"
        f'Exec="{_escape(executable)}" -m dockmoid_app\n'
        f"Icon={_escape(str(BRAND_PATH))}\n"
    )
    if (package.parent / "pyproject.toml").is_file():
        entry += f"Path={_escape(str(package.parent))}\n"
    return entry
