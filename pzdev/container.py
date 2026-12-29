"""Runs `pz-dev test` in a podman container with a desktop of its own, so that clients need no screen and no clicks.

Everything has the same path inside as outside, and processes are shared with the host. So the instances are
ordinary ones, which `list`, `limits` and `delete` outside know too. The folder desktop_image has the image.
"""
import hashlib
import os
import subprocess
import sys
import tempfile
from importlib import resources
from pathlib import Path

import pzserver
from pzserver import Problem

from . import eula, instances, limits
from .bridge import unpack
from .client import find_program

NO_DEVICE = "none"
# Settings of pz-dev that count inside as well.
VARIABLES = ("PZDEV_SOURCE", "PZDEV_PORT", "PZDEV_RENDER_NODE", "XDG_CONFIG_HOME", "XDG_STATE_HOME")


def _podman(*args, **options):
    try:
        return subprocess.run(["podman", *args], stdin=subprocess.DEVNULL, **options)
    except FileNotFoundError:
        raise Problem("--container needs podman, which was not found.") from None


def _image(tell):
    """The name of the image, which is built if this version of it does not exist yet."""
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp) / "image"
        unpack(resources.files("pzdev") / "desktop_image", folder)
        content = hashlib.sha256()
        for path in sorted(folder.iterdir()):
            content.update(f"{path.name}\0{path.stat().st_size}\0".encode() + path.read_bytes())
        image = f"localhost/pz-dev:{content.hexdigest()[:12]}"
        if _podman("image", "exists", image).returncode:
            tell(f"building the image {image}, which takes some minutes the first time ...")
            if _podman("build", "-t", image, str(folder), stdout=sys.stderr).returncode:
                raise Problem("podman could not build the image.")
    return image


def _devices():
    """The graphics cards that the desktop may try. With none of them the processor draws."""
    wanted = os.environ.get("PZDEV_RENDER_NODE")
    if wanted == NO_DEVICE:
        return []
    if wanted:
        if not Path(wanted).exists():
            raise Problem(f"PZDEV_RENDER_NODE: there is no {wanted}.")
        return [wanted]
    return [str(path) for path in sorted(Path("/dev/dri").glob("renderD*"))]


def _mount(path, is_writable=False):
    # podman reads this as CSV, so that a path may have commas and quotes.
    fields = ["type=bind", f"src={path}", f"dst={path}", *(() if is_writable else ("ro=true",))]
    return "--mount=" + ",".join('"' + field.replace('"', '""') + '"' for field in fields)


def _programs(tests):
    found = {"PZDEV_SERVER": find_program("server")}
    if any(test.clients for test in tests):
        found["PZDEV_CLIENT"] = find_program("client")
    for name, program in found.items():
        if not program:
            raise Problem(f"The {'client' if name == 'PZDEV_CLIENT' else 'dedicated server'} was not found. "
                          f"Give its folder in {name}.")
    return found


def command(tests, options, image):
    """The podman command that runs `pz-dev test` with these options."""
    programs = _programs(tests)
    # The built pz-dev is one file; otherwise these are the folders of the two projects.
    code = list(dict.fromkeys(Path(module.__file__).resolve().parent.parent for module in (sys.modules["pzdev"], pzserver)))
    writable = [instances.home(), limits.state_folder()]
    for folder in writable:
        folder.mkdir(parents=True, exist_ok=True)
    config = eula.config_path().parent
    files = [test.path.absolute() for test in tests]
    sources = [source for test in tests for source in test.sources]
    readable = [*code, *programs.values(), *files, *sources, *([config] if config.is_dir() else [])]
    variables = {"HOME": Path.home(), "PZDEV_HOME": instances.home(), **programs,
                 **{name: os.environ[name] for name in VARIABLES if os.environ.get(name)},
                 "PYTHONPATH": ":".join(map(str, code)), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"}
    return ["podman", "run", "--rm", "--pid=host", "--userns=keep-id", "--security-opt=label=disable", "--tz=local",
            f"--tmpfs={Path.home()}:rw,mode=0777",
            *(f"--device={device}" for device in _devices()),
            *(f"--env={name}={value}" for name, value in variables.items()),
            *(_mount(path) for path in dict.fromkeys(readable) if path not in writable),
            *(_mount(path, True) for path in writable),
            image, "python3", "-m", "pzdev", "test", *options, "--", *map(str, files)]


def run(tests, options, tell):
    """Becomes podman, so that signals such as Ctrl+C reach the pz-dev inside, which cleans up."""
    _programs(tests)  # before building an image for nothing
    line = command(tests, options, _image(tell))
    os.execvp(line[0], line)
