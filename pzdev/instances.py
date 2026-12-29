"""Instances: clients and servers with their own saves, mods and settings, which share the game files.

Each has a folder in the home of pz-dev with instance.json, lock.json and data/. The client `main` is the
real one: its data is ~/Zomboid, and pz-dev never deletes it.
"""
import fcntl
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import time
from contextlib import contextmanager
from pathlib import Path

from pzserver import Problem, Process, SandboxFile, Server

from .bridge import MOD_ID, Bridge, mod_folder
from .client import Client, check_program, find_program

MAIN = "main"
KINDS = ("client", "server")
FIRST_PORT, PORT_STEP = 16261, 10
MAX_RESET_ID = 1_000_000_000
# For a new server: closed to the outside, open to everybody who can reach it.
SERVER_INI = {"Public": "false", "Open": "true", "UPnP": "false", "RCONPort": "0", "PauseEmpty": "true"}
SETTINGS = {"client": ("program", "steam", "memory", "args"), "server": ("program", "steam", "memory", "port", "bridge")}


def home():
    path = os.environ.get("PZDEV_HOME")
    return Path(path).expanduser().absolute() if path else Path.home() / ".local/share/pz-dev"


def zomboid():
    return Path(os.environ.get("PZDEV_ZOMBOID") or "~/Zomboid").expanduser().absolute()


def _write_json(path, values):
    temp = path.with_name(f".{path.name}.new")
    temp.write_text(json.dumps(values, indent=2) + "\n", "utf-8")
    os.replace(temp, path)


def _read_json(path):
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise Problem(f"Cannot read {path}: {error}") from None


class Instance:
    def __init__(self, name):
        self.name = name
        self.folder = home() / name
        self.is_main = name == MAIN
        self.settings = {"kind": "client"} if self.is_main else _read_json(self.folder / "instance.json")
        if self.settings is None:
            raise Problem(f"There is no instance {name}. See them with: pz-dev list")
        self.kind = self.settings["kind"]
        self.data = zomboid() if self.is_main else self.folder / "data"
        self.mods, self.workshop = self.data / "mods", self.data / "Workshop"
        self.password_path = self.folder / "admin-password"
        self.account_path = self.folder / "account-password"
        program, steam, memory = (self.settings.get(key) for key in ("program", "steam", "memory"))
        args = shlex.split(self.settings.get("args", ""))
        # Whether a test mod wins over the same mod in the Workshop folder.
        self.is_test_first = not self.is_main and "-modfolders" not in args
        self.server = None
        if self.kind == "server":
            self.settings.setdefault("bridge", False)
            port = self.settings["port"]
            self.control = Process(program, self.data, name, state=self.folder / "state", port=port, udp_port=port + 1,
                                   steam=steam, memory=memory)
            self.server = Server(program, self.data, name, control=self.control)
        elif self.is_main:
            self.control = Client(self.data)
        else:
            self.control = Client(self.data, program, steam, memory, args, self.folder / "client.log")
        # The real client never gets one.
        self.bridge = None if self.is_main else Bridge(self.data, self.control.is_running)

    def check_kind(self, kind):
        if self.kind != kind:
            raise Problem(f"{self.name} is a {self.kind}; this is only for a {kind}.")

    # Locks

    @property
    def lock(self):
        """{"label", "since"} or None."""
        return _read_json(self.folder / "lock.json")

    @property
    def kept(self):
        """{"by", "since"} for a temporary instance of a test that was not deleted, or None."""
        return _read_json(self.folder / "kept.json")

    def keep(self, by):
        _write_json(self.folder / "kept.json", {"by": by, "since": time.time()})

    def check_lock(self, label):
        lock = self.lock
        if lock and lock["label"] != label:
            raise Problem(f"{self.name} is locked by \"{lock['label']}\" since {lock['since']}.")
        if label and not lock:
            raise Problem(f"{self.name} is not locked by \"{label}\" (any more).")

    @contextmanager
    def changing(self, label):
        """For every command that changes the instance: only one at a time, and only with the right label."""
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.folder / "busy", "w") as busy:
            try:
                fcntl.flock(busy, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Problem(f"Another command is changing {self.name}. Try again when it is done.") from None
            if not (self.folder / "busy").exists():
                raise Problem(f"{self.name} was deleted.")
            self.check_lock(label)
            yield

    def take_lock(self, label):
        """The lock keeps out everybody who does not give the label."""
        if not label.strip() or "\n" in label:
            raise Problem("The label has to be a single line and not empty.")
        if self.lock:
            raise Problem(f"{self.name} is already locked by \"{self.lock['label']}\".")
        # Somebody who has not locked it may be using it.
        if self.control.is_running():
            raise Problem(f"{self.name} is running, so somebody may be using it. Stop it first.")
        _write_json(self.folder / "lock.json", {"label": label, "since": time.strftime("%Y-%m-%d %H:%M")})

    def release_lock(self):
        (self.folder / "lock.json").unlink(missing_ok=True)

    # Settings

    def edit(self, changes):
        """changes: [(key, value)]; ini.NAME, sandbox.NAME and sandbox (a file to copy) are a server's own settings."""
        if self.is_main:
            raise Problem("main is the real client. Its settings are in Steam and in the game.")
        if self.control.is_running():
            raise Problem(f"{self.name} is running. Stop it first.")
        settings, files = dict(self.settings), {}
        for key, value in changes:
            area, dot, name = key.partition(".")
            if self.server and dot and area in ("ini", "sandbox"):
                if area not in files:
                    files[area] = self._settings_file(area)
                # A new server's ini has only a few lines until its first start.
                is_new = area == "ini" and not self.server.db_path.exists()
                files[area].set(name, value, create=is_new)
            elif self.server and key == "sandbox":
                files[key] = SandboxFile(Path(value).expanduser())
                files[key].path = self.server.sandbox_path
            else:
                _set(settings, key, value)
        for file in files.values():
            file.save()
        if self.server and settings["bridge"] != self.settings["bridge"]:
            self.install_bridge() if settings["bridge"] else self.remove_bridge()
        _write_json(self.folder / "instance.json", settings)

    def install_bridge(self):
        with mod_folder() as folder:
            self.server.add_local(folder)

    def remove_bridge(self):
        if MOD_ID in self.server.mods() or any(mod.id == MOD_ID for mod in self.server.local_mods()):
            self.server.remove(MOD_ID)

    def _settings_file(self, area):
        if area == "ini":
            return self.server.ini()
        if not self.server.sandbox_path.exists():
            raise Problem("The sandbox options do not exist yet. Start the server once first.")
        return self.server.sandbox()

    def admin_password(self):
        """For the first start of a server. It is kept in a file that only the user can read."""
        if self.server.db_path.exists():
            return None
        return _secret(self.password_path)

    def account_password(self):
        """For the account that this client makes on servers without Steam."""
        return _secret(self.account_path)

    def delete_world(self):
        """The next start of the server makes a new world. Settings, mods and accounts stay."""
        self.server.check_stopped()
        ini = self.server.ini()
        if "ResetID" in ini:
            # Clients compare it to find out that what they keep of the old world is out of date.
            ini.set("ResetID", str(secrets.randbelow(MAX_RESET_ID)))
            ini.save(backup=False)
        if self.server.saves_path.exists():
            shutil.rmtree(self.server.saves_path)

    def delete(self):
        shutil.rmtree(self.folder)


def _secret(path):
    """A password that is made once and kept in a file that only the user can read."""
    if not path.exists():
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            file.write(secrets.token_urlsafe(12) + "\n")
    return path.read_text("utf-8").strip()


def check_port(value, name):
    if not re.fullmatch("[0-9]{1,5}", value) or not 1024 <= int(value) <= 65534:
        raise Problem(f"{name} has to be a number from 1024 to 65534.")
    return int(value)


def check_memory(value):
    if not re.fullmatch("[1-9][0-9]*[mMgG]", value):
        raise Problem("memory has to look like 4g or 3072m, or be empty for the game's own setting.")
    return value


def _set(settings, key, value):
    kind = settings["kind"]
    if key not in SETTINGS[kind]:
        more = ", ini.NAME, sandbox.NAME, sandbox" if kind == "server" else ""
        raise Problem(f"A {kind} has no setting {key}. It has: {', '.join(SETTINGS[kind])}{more}.")
    if key == "program":
        settings[key] = str(check_program(kind, value))
    elif key in ("steam", "bridge"):
        if value not in ("on", "off"):
            raise Problem(f"{key} has to be on or off.")
        settings[key] = value == "on"
    elif key == "memory":
        settings[key] = check_memory(value) if value else None
    elif key == "port":
        settings[key] = check_port(value, key)
    else:
        try:
            parts = shlex.split(value)
        except ValueError as error:
            raise Problem(f"Cannot read args: {error}") from None
        if any(part.startswith("-cachedir") for part in parts):
            raise Problem("args cannot have -cachedir: pz-dev sets it.")
        settings[key] = value


def names():
    """main first, then the others."""
    folder = home()
    found = sorted(path.parent.name for path in folder.glob("*/instance.json")) if folder.is_dir() else []
    return [MAIN, *found]


def free_port():
    used = [Instance(name).settings.get("port") for name in names()]
    port = check_port(os.environ.get("PZDEV_PORT") or str(FIRST_PORT), "PZDEV_PORT")
    while any(other is not None and abs(other - port) < 2 for other in used) or not _is_free(port):
        port += PORT_STEP
    return port


def _is_free(port):
    """Whether no other program uses the port now, such as a server that pz-dev does not know."""
    for number in (port, port + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            try:
                probe.bind(("", number))
            except OSError:
                return False
    return True


def create(kind, name, changes):
    home().mkdir(parents=True, exist_ok=True)
    folder = os.open(home(), os.O_RDONLY)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX)  # two at the same time would choose the same port
        return _create(kind, name, changes)
    finally:
        os.close(folder)


def _create(kind, name, changes):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", name):
        raise Problem("The name can only have letters, digits, - and _.")
    if (home() / name).exists() or name == MAIN:
        raise Problem(f"There is already an instance {name}.")
    settings = {"kind": kind, "program": None, "steam": True, "memory": None}
    settings.update({"port": free_port(), "bridge": False} if kind == "server" else {"args": ""})
    own = [(key, value) for key, value in changes if key in SETTINGS[kind]]
    for key, value in own:
        _set(settings, key, value)
    if not settings["program"]:
        program = find_program(kind)
        if not program:
            what = "the game" if kind == "client" else "Project Zomboid Dedicated Server"
            raise Problem(f"Steam's copy of {what} was not found. Give its folder with program=FOLDER.")
        settings["program"] = str(program)
    folder = home() / name
    folder.mkdir(mode=0o700)
    try:
        _write_json(folder / "instance.json", settings)
        instance = Instance(name)
        instance.data.mkdir()
        if instance.server:
            ini = instance.server.ini(create=True)
            for key, value in SERVER_INI.items():
                ini.set(key, value, create=True)
            ini.save()
            if settings["bridge"]:
                instance.install_bridge()
        instance.edit([change for change in changes if change not in own])
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return Instance(name)
