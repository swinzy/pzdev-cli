"""The other side of the game mod pzdev-bridge. Its PROTOCOL.md describes the files; this is version 1 of it."""
import json
import os
import re
import secrets
import shutil
import tempfile
import time
from contextlib import contextmanager
from importlib import resources
from pathlib import Path

from pzserver import Problem

from .luatext import literal

PROTOCOL = 1
MOD_ID = "pzdev-bridge"
SESSION_HOURS = 24
POLL_SECONDS = 0.1
# The bridge ends a step by itself; this much later the game counts as frozen.
EXTRA_SECONDS = 30
DEFAULT_TIMEOUT = 30
DROP_SECONDS = 10
# state.json is written once per second.
FRESH_SECONDS = 5
# Without this file the game empties default.txt at its next start.
RESET_FILE = "reset-mods-42_00.txt"
OFF_LINE = re.compile(r"\[pzdev-bridge\] off: (\w+)")
OFF_REASONS = {"protocol": "pz-dev and the mod do not fit together", "folder": "its data folder is another one",
               "expired": f"it was started more than {SESSION_HOURS} hours ago", "public": "the server is public",
               "address": "the client joined another server"}


@contextmanager
def mod_folder():
    """The mod's files: inside the built pz-dev, or in the project of the mod."""
    packed = resources.files("pzdev") / "bridge_mod"
    if packed.is_dir():
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / MOD_ID
            _unpack(packed, target)
            yield target
        return
    project = Path(__file__).resolve().parent.parent
    for folder in (project / MOD_ID, project.parent / MOD_ID):
        if (folder / "mod" / MOD_ID).is_dir():
            yield folder / "mod" / MOD_ID
            return
    raise Problem("This copy of pz-dev was built without the mod pzdev-bridge.")


def _unpack(source, target):
    target.mkdir()
    for entry in source.iterdir():
        if entry.is_dir():
            _unpack(entry, target / entry.name)
        else:
            (target / entry.name).write_bytes(entry.read_bytes())


def enable_in_client(data):
    """Puts the bridge into the list of mods that the client loads for its main menu."""
    folder = data / "mods"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "default.txt"
    text = path.read_text("utf-8", errors="replace") if path.exists() else ""
    if not re.search(r"^\s*mods\s*\{", text, re.MULTILINE):
        text = "VERSION = 1,\n\nmods\n{\n}\n\nmaps\n{\n}\n"
    if not re.search(rf"^\s*mod\s*=\s*\\?{MOD_ID}\s*,", text, re.MULTILINE):
        text = re.sub(r"^(\s*mods\s*\{)", rf"\1\n    mod = {MOD_ID},", text, count=1, flags=re.MULTILINE)
        path.write_text(text, "utf-8")
    (folder / RESET_FILE).touch()


def _read_json(path):
    """None if the file is missing or not finished."""
    try:
        text, end = path.read_text("utf-8").rstrip("\n").rsplit("\n", 1)
        return json.loads(text) if end == "end" else None
    except (FileNotFoundError, ValueError):
        return None


class Bridge:
    """The bridge in one instance. is_running: a function that tells whether the game runs."""

    def __init__(self, data, is_running):
        self.data, self.is_running = Path(data).resolve(), is_running
        self.root = self.data / "mod_storage" / MOD_ID
        self.session_path = self.root / "session.lua"
        try:
            found = re.search(r'session = "([0-9a-f]+)"', self.session_path.read_text("utf-8"))
        except FileNotFoundError:
            found = None
        self.session = found[1] if found else None

    @property
    def folder(self):
        return self.root / self.session

    def open(self, role, instance, server=None, accept_terms=False):
        """Before the game starts. Everything from earlier starts becomes invalid."""
        self.close()
        session = secrets.token_hex(16)
        (self.root / session / "in").mkdir(parents=True, mode=0o700)
        values = {"protocol": PROTOCOL, "session": session, "role": role, "instance": instance,
                  "folder": str(self.data), "server": server, "accept_terms": True if accept_terms else None,
                  "expires": int((time.time() + SESSION_HOURS * 3600) * 1000)}
        lines = "".join(f"  {key} = {literal(value)},\n" for key, value in values.items() if value is not None)
        self._write(self.session_path, f"return {{\n{lines}}}\n")
        self.session = session

    def close(self):
        """After the game has ended, and before a start without the bridge."""
        self.session_path.unlink(missing_ok=True)
        if self.root.is_dir():
            for folder in self.root.iterdir():
                if folder.is_dir() and re.fullmatch("[0-9a-f]{16,64}", folder.name):
                    shutil.rmtree(folder)
        self.session = None

    @staticmethod
    def _write(path, text):
        """In one step, and readable by the owner only: a join has passwords."""
        temp = path.with_suffix(".tmp")
        temp.unlink(missing_ok=True)
        with open(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="ascii") as file:
            file.write(text)
        os.replace(temp, path)

    def state(self):
        """{"state", "reason", "time"} or None if the bridge has not said anything yet."""
        found = _read_json(self.folder / "state.json") if self.session else None
        return found if found and found.get("session") == self.session else None

    def is_ready_for(self, *states):
        """Whether the bridge is in one of these states and still gets time from the game."""
        state = self.state()
        return bool(state and state["state"] in states and time.time() - state["time"] / 1000 < FRESH_SECONDS)

    def send(self, kind, **fields):
        """Returns the number of the command, for result()."""
        counter = self.folder / "sent"
        number = int(counter.read_text()) if counter.exists() else 0
        if number and not (self.folder / "answered").exists():
            self._drop(number)
        (self.folder / "answered").unlink(missing_ok=True)
        number += 1
        counter.write_text(str(number))
        body = ", ".join(f"{key} = {literal(value)}" for key, value in {"kind": kind, **fields}.items()
                         if value is not None)
        self._write(self.folder / "in" / f"{number:06}.lua", f"return {{ {body} }}\n")
        return number

    def _drop(self, number):
        """Waits for the answer to a command that somebody has given up on: the bridge takes one at a time."""
        deadline = time.monotonic() + DROP_SECONDS
        while not self.result(number):
            if time.monotonic() > deadline:
                raise Problem("The game is still busy with an earlier command.")
            time.sleep(POLL_SECONDS)

    def _out(self, number):
        return self.folder / "out" / f"{number:06}.json"

    def result(self, number):
        """The result, once: {"status", "value", "message", "trace", "ms"}. None if there is none yet."""
        found = _read_json(self._out(number))
        if found:
            self._out(number).unlink()
            (self.folder / "answered").touch()
        return found

    def call(self, kind, seconds=DEFAULT_TIMEOUT, **fields):
        """send() and result(). seconds: how long the command itself may take."""
        number = self.send(kind, **fields)
        deadline = time.monotonic() + seconds + EXTRA_SECONDS
        while True:
            is_running = self.is_running()  # before the result, so that a last one is not missed
            found = self.result(number)
            if found:
                return found
            state = self.state()
            if state and state["state"] == "off":
                raise Problem(off_problem(state["reason"]))
            if not is_running:
                raise Problem("The game has ended.")
            if time.monotonic() > deadline:
                raise Problem(f"The game has not answered for {seconds + EXTRA_SECONDS:g} seconds.")
            time.sleep(POLL_SECONDS)


def off_problem(reason):
    return f"The mod pzdev-bridge has turned itself off: {OFF_REASONS.get(reason, reason)}."


def off_reason(log):
    """The reason if the bridge refused to start, from the log of this start."""
    found = OFF_LINE.search(log)
    return found[1] if found else None
