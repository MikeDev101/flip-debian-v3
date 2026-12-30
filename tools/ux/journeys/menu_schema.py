"""Read the compiled Menu's catalog and storage bound for host GUI checks."""
from pathlib import Path
import re


def menu_apps(gui_dir):
    """Names in APPS order, admitting only a table the Menu can actually hold."""
    gui = Path(gui_dir)
    source = (gui / "apps.c").read_text()
    table = re.search(r"APPS\[\] = \{(.*?)\n\};", source, re.S)
    names = re.findall(r'\{\s*\w+,\s*"([^"]+)",\s*\w+\s*(?:,\s*true\s*)?\}', table.group(1)) if table else []
    capacity = re.search(r"(?m)^#define\s+MENU_MAX\s+(\d+)\s*$", (gui / "menu.c").read_text())
    if not capacity or not 4 <= len(names) <= int(capacity.group(1)):
        raise RuntimeError(f"cannot read the Menu's APPS table from {gui}/apps.c: {names}")
    return names
