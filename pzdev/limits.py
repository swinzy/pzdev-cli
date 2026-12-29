"""A limit on how many instances run at once on this machine, and a queue in order of arrival.

A slot and a place in the queue are files with an flock. The game process inherits the open file of its
slot, so the slot is free as soon as the process is gone, however it ended. A waiting pz-dev holds its place
in the same way. Everything else happens while holding the lock on the file "mutex".
"""
import fcntl
import hashlib
import json
import os
import secrets
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from pzserver import Problem

KINDS = ("server", "client")
POLL_SECONDS = 1
TIME_FORMAT = "%Y-%m-%d %H:%M"


def _folder(variable, default):
    path = os.environ.get(variable)
    return (Path(path) if path else Path.home() / default) / "pz-dev"


def config_path():
    return _folder("XDG_CONFIG_HOME", ".config") / "limits.json"


def state_folder():
    return _folder("XDG_STATE_HOME", ".local/state")


def read():
    """{"server": number or None, "client": number or None}; None is no limit."""
    path = config_path()
    try:
        found = json.loads(path.read_text("utf-8"))
        values = {kind: found.get(f"{kind}s") for kind in KINDS}
        if any(value is not None and (type(value) is not int or value < 1) for value in values.values()):
            raise ValueError("not a number from 1")
        return values
    except FileNotFoundError:
        return dict.fromkeys(KINDS)
    except (OSError, ValueError, AttributeError) as error:
        raise Problem(f"Cannot read {path}: {error}") from None


def change(pairs):
    """pairs: [("servers", "5"), ("clients", "off")]"""
    values = read()
    for key, value in pairs:
        if key not in ("servers", "clients"):
            raise Problem(f"There is no limit {key}. There are: servers, clients.")
        if value != "off" and not (value.isascii() and value.isdecimal() and int(value) > 0):
            raise Problem(f"{key} has to be a number from 1, or off for no limit.")
        values[key[:-1]] = None if value == "off" else int(value)
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    with os.fdopen(handle, "w") as file:
        json.dump({f"{kind}s": value for kind, value in values.items()}, file)
    os.replace(temp, path)


@contextmanager
def _mutex():
    folder = state_folder()
    for name in ("slots", "queue"):
        (folder / name).mkdir(parents=True, exist_ok=True)
    with open(folder / "mutex", "w") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield folder


def _create(path, values):
    """A new file that is locked until its last open copy is closed."""
    handle = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    fcntl.flock(handle, fcntl.LOCK_EX)
    os.write(handle, json.dumps(values).encode())
    return handle


def _held(folder):
    """[(path, values)] of the files that somebody holds, oldest first. The others are deleted."""
    found = []
    for path in sorted(folder.glob("*.json")):
        with open(path, encoding="utf-8") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                found.append((path, json.load(file)))
                continue
            path.unlink()
    return found


def overview():
    """(slots, queue): lists of {"kind" or "needs", "instance", "by", "since"}."""
    with _mutex() as folder:
        slots = [values for _, values in _held(folder / "slots")]
        return sorted(slots, key=_started), [values for _, values in _held(folder / "queue")]


def _fits(needs, used, limits):
    return all(not count or limits[kind] is None or used[kind] + count <= limits[kind]
               for kind, count in needs.items())


class Slots:
    """The slots of some instances that start together. files: {instance name: open file}"""

    def __init__(self, files):
        self.files = files

    def give(self, instance):
        """Lets the next start of this instance hold its slot."""
        instance.control.pass_fds = (self.files[instance.name],)

    def close(self):
        """Processes that have started keep their slots."""
        for handle in self.files.values():
            os.close(handle)
        self.files = {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def acquire(wanted, by=None, minutes=None, tell=print, is_first=False):
    """Waits until all of them may start. wanted: {instance name: kind}. minutes: the longest wait.

    is_first: do not wait for those who came earlier, only for a free slot. For a client that joins a running
    server: otherwise the two could wait for each other, the server for its client and the queue for the server.
    """
    needs = {kind: list(wanted.values()).count(kind) for kind in KINDS}
    since = time.time()
    deadline = None if minutes is None else time.monotonic() + minutes * 60
    ticket = path = shown = None
    try:
        while True:
            with _mutex() as folder:
                limits = read()
                for kind, count in needs.items():
                    if limits[kind] is not None and count > limits[kind]:
                        raise Problem(f"This needs {count} {kind}s, but the limit is {limits[kind]}. "
                                      "See: pz-dev limits")
                queue = _held(folder / "queue")
                if ticket is None:
                    number = int(queue[-1][0].stem) + 1 if queue else 1
                    path = folder / "queue" / f"{number:08}.json"
                    ticket = _create(path, {"needs": needs, "instance": ", ".join(wanted), "by": by, "since": since})
                earlier = 0 if is_first else sum(other.name < path.name for other, _ in queue)
                slots = [values for _, values in _held(folder / "slots")]
                used = {kind: sum(slot["kind"] == kind for slot in slots) for kind in KINDS}
                if not earlier and _fits(needs, used, limits):
                    files = {}
                    for name, kind in wanted.items():
                        values = {"kind": kind, "instance": name, "by": by, "since": since}
                        files[name] = _create(folder / "slots" / f"{secrets.token_hex(8)}.json", values)
                    return Slots(files)
            text = "\n  ".join([f"waiting, number {earlier + 1} in the queue; running:",
                                *(describe(slot) for slot in sorted(slots, key=_started))])
            if text != shown:
                shown = text
                tell(text)
            if deadline is not None and time.monotonic() >= deadline:
                raise Problem(f"No place became free within {minutes:g} minutes.")
            time.sleep(POLL_SECONDS)
    finally:
        if ticket is not None:
            path.unlink(missing_ok=True)
            os.close(ticket)


def describe(entry):
    return f"{entry['kind']} {entry['instance']}{owner(entry)}"


def owner(entry):
    since = time.strftime(TIME_FORMAT, time.localtime(_started(entry)))
    return (f" for \"{entry['by']}\"" if entry["by"] else "") + f" since {since}"


def _started(entry):
    """Unix time, because containers may have another time zone. Version 0.1.0 wrote local time at first."""
    since = entry["since"]
    return time.mktime(time.strptime(since, TIME_FORMAT)) if isinstance(since, str) else since


@contextmanager
def downloading(program, tell=print):
    """Two servers must not download Workshop items into the same program folder at the same time."""
    folder = state_folder()
    folder.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(str(Path(program).resolve()).encode()).hexdigest()[:16]
    with open(folder / f"download-{name}", "w") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            tell("waiting for another server that uses the same program folder and may be downloading mods ...")
            fcntl.flock(file, fcntl.LOCK_EX)
        yield
