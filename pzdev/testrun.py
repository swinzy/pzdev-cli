"""Runs test files: a temporary server and clients for each, the steps in order, and what came out."""
import os
import re
import secrets
import subprocess
import time
from collections import Counter
from pathlib import Path

from pzserver import Problem

from . import instances, keys, limits, play
from .bridge import DEFAULT_TIMEOUT
from .console import warn
from .fields import find_mods, find_source
from .install import install_test
from .luatext import ascii_source, read_entries

MAX_CLIENTS = 8
PICTURE_SECONDS = 5
# "Exception thrown", the exception, "Stack trace:" and the first line of it.
ENTRY_LINES = 4
PASSED, FAILED, ERROR = "passed", "failed", "error"
ACTION_START, ACTION_STOP, ACTION_KEYS = "start", "stop", "keys"
# On top of the time that the keys themselves take.
KEYS_EXTRA_SECONDS = 10
# The game logs these itself for every mod without the two folders.
HARMLESS = re.compile(r"NoSuchFileException: .*/media/(AnimSets|actiongroups) ")
# The exception, and the first line of its stack trace if there is one.
EXCEPTION = re.compile(r"Exception thrown\s*\n\s*(\S.*)\n(?:\s*Stack trace:\s*\n\s*(\S.*)\n)?")
# Errors of Lua itself, which the bridge reports with the step.
LUA_ERROR = "se.krka.kahlua.vm.KahluaException"
LUA_FRAME = "se.krka.kahlua.vm.KahluaThread."


class LogWatch:
    """Java exceptions in the new part of a log. The bridge cannot see them."""

    def __init__(self, path):
        self.path, self.position = path, 0

    def new(self):
        try:
            with open(self.path, "rb") as file:
                file.seek(self.position)
                data = file.read()
        except FileNotFoundError:
            return []
        # An entry at the end that is not complete yet waits for the next time.
        end = data.rfind(b"\n") + 1
        entry = data.rfind(b"Exception thrown", 0, end)
        if entry >= 0 and data.count(b"\n", entry, end) < ENTRY_LINES:
            end = data.rfind(b"\n", 0, entry) + 1
        self.position += end
        text = data[:end].decode("utf-8", errors="replace")
        return [match[1].strip() for match in EXCEPTION.finditer(text)
                if not HARMLESS.search(match[1]) and not match[1].startswith(LUA_ERROR)
                and LUA_FRAME not in (match[2] or "")]


class TestFile:
    def __init__(self, path):
        self.path = Path(path)
        try:
            text = self.path.read_text("utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise Problem(f"Cannot read {path}: {error}") from None
        try:
            values = {"clients": 1, "mods": [], **read_entries(text, ("clients", "mods"))}
        except Problem as problem:
            raise Problem(f"{path}: {problem}") from None
        self.clients, self.mods = values["clients"], values["mods"]
        if not isinstance(self.clients, int) or self.clients > MAX_CLIENTS:
            raise Problem(f"{path}: clients has to be a number from 0 to {MAX_CLIENTS}.")
        if not isinstance(self.mods, list):
            raise Problem(f"{path}: mods has to be a list of paths.")
        self.sources = [find_source(mod, self.path.absolute().parent) for mod in self.mods]
        for source in self.sources:
            find_mods(source)
        self.text = ascii_source(text)


def run_file(test, tell, is_kept=False, by=None, minutes=None, memory=None):
    """tell(text): progress for a person. Returns what --json prints for this file.

    is_kept: also after a pass. by: who runs the test. minutes: the longest wait for free slots.
    """
    report = {"file": str(test.path), "status": ERROR, "message": None, "steps": [], "kept": []}
    found, slots = {}, None
    prefix = f"test-{secrets.token_hex(3)}"
    names = {name: f"{prefix}-{name}" for name in ("server", *(f"client{n + 1}" for n in range(test.clients)))}
    try:
        slots = limits.acquire({name: "server" if key == "server" else "client" for key, name in names.items()},
                               by, minutes, lambda text: tell("  " + text.replace("\n", "\n  ")))
        steps = _set_up(test, names, found, slots, memory, tell)
        _run_steps(test, steps, found, report, tell)
    except Problem as problem:
        report["message"] = str(problem)
        tell(f"  error    {problem}")
    except BaseException:
        _clean_up(found, False, by, tell)
        raise
    if report["status"] != PASSED:
        is_kept = True
        _take_pictures(found)
    _clean_up(found, is_kept, by, tell)
    if slots:
        slots.close()
    if is_kept:
        report["kept"] = [{"instance": instance.name, "folder": str(instance.folder),
                           "log": str(instance.control.log_path)} for instance in found.values()]
    return report


def _set_up(test, names, found, slots, memory, tell):
    """Returns the steps. A client whose first step starts it is not running yet."""
    started = time.monotonic()
    for key, name in names.items():
        own = [("bridge", "on"), ("memory", memory or "")] if key == "server" else []
        found[key] = instance = instances.create("server" if own else "client", name, [("steam", "off"), *own])
        instance.take_lock(f"pz-dev test {test.path.name}")
        slots.give(instance)
    server = found["server"]
    if test.sources:
        new, mods = server.server.plan_local(server.server.mod_list(), *test.sources)
        for mod in mods:
            server.server.copy_local(mod)
        server.server.save_mod_list(new)
        missing = server.server.missing_requirements()
        if missing:
            raise Problem("; ".join(f"{name} requires {needed}, which is not in mods" for name, needed in missing))
    play.prepare_server(server)
    tell("  starting a server ...")
    server.control.start(admin_password=server.admin_password())
    play.wait_ready(server)
    # Before the clients, which take much longer to start.
    steps, running = _plan(test, server)
    if running:
        tell(f"  starting {len(running)} client(s) ...")
    joins = []
    for name, client in found.items():
        if name != "server":
            install_test(client, test.sources, is_quiet=True)
        if name in running:
            joins.append(play.Join(client, server))
            joins[-1].start()
    play.wait_joined(joins)
    tell(f"  ready after {time.monotonic() - started:.0f} s")
    return steps


def _plan(test, server):
    """(steps, names of the clients that run from the beginning)"""
    result = server.bridge.call("plan", file=test.path.name, source=test.text)
    if result["status"] != PASSED:
        raise Problem(f"not a valid test: {result['message']}")
    plan = result["value"]
    # An empty Lua table is an object in JSON.
    if plan["clients"] != test.clients or list(plan["mods"] or []) != test.mods:
        raise Problem("clients and mods have to be plain values in the table that the file returns.")
    steps = list(plan["steps"] or [])
    if not steps:
        raise Problem("the test has no steps.")
    clients = [f"client{number + 1}" for number in range(test.clients)]
    first = {}
    for step in steps:
        if step["on"] not in ("server", *clients):
            raise Problem(f"the step \"{step['name']}\" is on {step['on']}, which the test does not have.")
        first.setdefault(step["on"], step.get("action"))
    at_start = [name for name in clients if first.get(name) != ACTION_START]
    running = {"server", *at_start}
    for step in steps:
        name, action = step["on"], step.get("action")
        if (name in running) == (action == ACTION_START):
            raise Problem(f"the step \"{step['name']}\" cannot work, because {name} is "
                          f"{'already' if name in running else 'not'} running then.")
        if action == ACTION_KEYS:
            try:
                keys.parse(step["keys"])
            except Problem as problem:
                raise Problem(f"the step \"{step['name']}\": {problem}") from None
            if not os.environ.get("PZDEV_KEYS"):
                raise Problem(f"the step \"{step['name']}\" presses keys, which works only with --container "
                              "or your own command in PZDEV_KEYS.")
        if action == ACTION_START:
            running.add(name)
        elif action == ACTION_STOP:
            running.remove(name)
    return steps, at_start


def _act(step, client, server):
    """Starts or stops a client in the middle of a test, or presses keys in it."""
    if step["action"] == ACTION_KEYS:
        actions, seconds = keys.parse(step["keys"])
        if not client.control.is_running():
            raise Problem("The game has ended.")
        try:
            play.run_for_client(os.environ["PZDEV_KEYS"], client, *actions, seconds=seconds + KEYS_EXTRA_SECONDS)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            output = (getattr(error, "stderr", None) or b"").decode(errors="replace").strip()
            raise Problem(f"PZDEV_KEYS does not work: {output or error}") from None
        return
    if step["action"] == ACTION_STOP:
        play.quit_client(client, step.get("timeout") or play.STOP_SECONDS)
        client.bridge.close()
        return
    join = play.Join(client, server, step.get("timeout") or play.JOIN_SECONDS)
    join.start()
    play.wait_joined([join])


def _run_steps(test, steps, found, report, tell):
    logs = {name: LogWatch(instance.control.log_path) for name, instance in found.items()}
    for log in logs.values():
        log.new()  # what came before the first step
    results, report["status"] = {}, PASSED
    for number, step in enumerate(steps, 1):
        entry = {"name": step["name"], "on": step["on"], "status": "skipped", "message": None, "trace": None,
                 "seconds": None, "value": None, "warnings": []}
        report["steps"].append(entry)
        if report["status"] != PASSED:
            tell(f"  skipped  {step['name']} ({step['on']})")
            continue
        timeout = step.get("timeout") or DEFAULT_TIMEOUT
        started = time.monotonic()
        instance = found[step["on"]]
        try:
            if step.get("action"):
                if step["action"] == ACTION_START:
                    logs[step["on"]] = LogWatch(instance.control.log_path)  # the game begins a new file
                _act(step, instance, found["server"])
                entry["status"] = PASSED
            else:
                result = instance.bridge.call("step", file=test.path.name, source=test.text, step=number,
                                              results=results, timeout=timeout, seconds=timeout)
                entry.update({key: result.get(key) for key in ("status", "message", "trace", "value")})
        except Problem as problem:
            entry.update(status=ERROR, message=str(problem))
        entry["seconds"] = round(time.monotonic() - started, 1)
        entry["warnings"] = [{"instance": name, "exception": text, "count": count}
                             for name, log in logs.items() for text, count in Counter(log.new()).items()]
        if entry["warnings"] and entry["status"] == PASSED and step.get("exceptions") == "fail":
            count = sum(warning["count"] for warning in entry["warnings"])
            entry.update(status=FAILED, message=f"{count} Java exception{'s' if count > 1 else ''}")
        results[step["name"]] = entry["value"]
        if entry["status"] != PASSED:
            report["status"] = FAILED
        _tell_step(entry, tell)


def _tell_step(entry, tell):
    message = f": {entry['message']}" if entry["message"] else ""
    tell(f"  {entry['status']:<8} {entry['name']} ({entry['on']}, {entry['seconds']} s){message}")
    for line in (entry["trace"] or "").strip().splitlines():
        tell(f"             {line.strip()}")
    for warning in entry["warnings"]:
        times = f" ({warning['count']} times)" if warning["count"] > 1 else ""
        tell(f"           Java exception in {warning['instance']}{times}: {warning['exception']}")


def _take_pictures(found):
    command = os.environ.get("PZDEV_PICTURE")
    for name, client in found.items():
        if name == "server":
            continue
        if command and client.control.is_running():
            path = client.data / "Screenshots/failure.png"
            path.parent.mkdir(exist_ok=True)
            try:
                play.run_for_client(command, client, str(path))
                continue
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                warn(f"PZDEV_PICTURE does not work: {error}")
        if not client.bridge.is_ready_for(*play.QUIT_STATES):
            continue
        try:
            if client.bridge.call("screenshot", seconds=0, name="failure")["status"] != PASSED:
                continue
        except Problem:
            continue
        deadline = time.monotonic() + PICTURE_SECONDS
        while not (client.data / "Screenshots/failure.png").exists() and time.monotonic() < deadline:
            time.sleep(play.POLL_SECONDS)


def _clean_up(found, is_kept, by, tell):
    """Clients first, so that they leave in an orderly way."""
    for name, instance in reversed(found.items()):
        try:
            play.stop(instance, force=True)
            if is_kept:
                instance.keep(by)
                instance.release_lock()
            else:
                instance.delete()
        except (Problem, OSError) as problem:
            tell(f"  Cannot clean up {instance.name}: {problem}")
