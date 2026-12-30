#!/usr/bin/env python3
"""Builds dist/pz-dev: the whole tool, with the pzserver package, as one file that Python runs directly."""
import shutil
import sys
import tempfile
import zipapp
from pathlib import Path

HERE = Path(__file__).resolve().parent
TARGET = HERE / "dist" / "pz-dev"
# In this project once it has pz-server as a submodule, until then next to it.
PZSERVER = next((folder / "pzserver" for folder in (HERE / "pzserver-cli", HERE.parent / "pzserver-cli")
                 if (folder / "pzserver" / "__init__.py").is_file()), None)
if not PZSERVER:
    sys.exit("The project pzserver-cli is neither in this folder nor next to it.")
BRIDGE = next((folder for folder in (HERE / "pzdev-bridge/mod/pzdev-bridge", HERE.parent / "pzdev-bridge/mod/pzdev-bridge")
               if (folder / "42/mod.info").is_file()), None)
if not BRIDGE:
    sys.exit("The project pzdev-bridge is neither in this folder nor next to it.")

with tempfile.TemporaryDirectory() as temp:
    for package in (HERE / "pzdev", PZSERVER):
        shutil.copytree(package, Path(temp) / package.name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(HERE / "pzdev" / "__main__.py", temp)
    shutil.copytree(BRIDGE, Path(temp) / "pzdev" / "bridge_mod")
    # Not inside the mod, because that is copied into instances.
    (Path(temp) / "pzdev" / "bridge_licenses").mkdir()
    for name in ("LICENSE", "LICENSE-ARTWORK.md"):
        shutil.copy(BRIDGE.parent.parent / name, Path(temp) / "pzdev" / "bridge_licenses")
    shutil.copy(HERE / "LICENSE", Path(temp) / "pzdev" / "LICENSE")
    shutil.copy(PZSERVER.parent / "LICENSE", Path(temp) / "pzserver" / "LICENSE")
    TARGET.parent.mkdir(exist_ok=True)
    zipapp.create_archive(temp, TARGET, interpreter="/usr/bin/env python3", compressed=True)
print(TARGET)
