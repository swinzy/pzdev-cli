"""Stands in for the mod pzdev-bridge, inside the stand-ins for the client and the server.

It knows no Lua. Comments in a test file tell it what the steps give: --step 1 passed 5
"""
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

data = Path(next(arg for arg in sys.argv if arg.startswith("-cachedir=")).partition("=")[2])
root = data / "mod_storage/pzdev-bridge"
writing = threading.Lock()
mode = os.environ.get("FAKE_BRIDGE_MODE", "")


def unquote(text):
    return bytes(int(part[1:]) if part[0] == "\\" else ord(part)
                 for part in re.findall(r"\\\d{3}|[^\\]", text)).decode()


def field(text, name):
    match = re.search(rf'\b{name} = (?:"([^"]*)"|([\w.]+))', text)
    return None if not match else match[2] if match[1] is None else unquote(match[1])


def write(path, values):
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(values) + "\nend\n")


def log(role, text):
    print(text, flush=True)
    if role == "client":
        with open(data / "console.txt", "a") as file:
            file.write(text + "\n")


def main(role):
    try:
        session = (root / "session.lua").read_text()
    except FileNotFoundError:
        return
    if field(session, "protocol") != "1" or field(session, "role") != role or field(session, "folder") != str(data):
        log(role, "[pzdev-bridge] off: invalid")
        return
    folder = root / field(session, "session")
    state, number, joined = {"name": "ready" if role == "server" else "menu", "reason": None}, 1, None
    if role == "client" and "accept_terms = true" not in session and mode == "terms":
        state["name"] = "terms"

    def report():
        while True:
            with writing:
                if state["name"] != "loading":
                    write(folder / "state.new", {"session": folder.name, "state": state["name"],
                                                 "reason": state["reason"], "time": time.time() * 1000})
                    (folder / "state.new").replace(folder / "state.json")
            time.sleep(0.1)

    write(folder / "state.json", {"session": folder.name, "state": state["name"], "reason": None,
                                  "time": time.time() * 1000})
    threading.Thread(target=report, daemon=True).start()
    while True:
        time.sleep(0.02)
        if joined and (data / "clicked").exists():
            state["name"] = "in_game"
            write(folder / "out" / f"{joined:06}.json", {"number": joined, "status": "passed", "value": None})
            joined = None
        path = folder / "in" / f"{number:06}.lua"
        if not path.exists():
            continue
        command = path.read_text()
        path.unlink()
        kind, result = field(command, "kind"), {"number": number, "status": "passed", "value": None,
                                                "message": None, "trace": None, "ms": 1}
        source = field(command, "source") or ""
        if kind in ("join", "step"):
            float(field(command, "timeout"))
        if kind == "join":
            (data / "joined-as").write_text(f"{field(command, 'username')} {field(command, 'password')}")
            if mode == "refuse":
                state.update(name="failed", reason="Wrong password")
                result.update(status="failed", message="Wrong password")
            else:
                joined, number = number, number + 1
                with writing:
                    state["name"] = "loading"
                    write(folder / "state.json", {"session": folder.name, "state": "loading", "reason": None,
                                                  "time": time.time() * 1000})
                log(role, "game loading took 3 seconds")
                continue
        elif kind == "plan":
            steps = [{"on": on, "name": name, "timeout": 5, **({"exceptions": "fail"} if mode == "strict" else {}),
                      **({"action": action} if action else {}), **({"keys": keys} if keys else {})}
                     for on, name, action, keys in re.findall(
                         r'on = "(\w+)", name = "([^"]+)"(?:, action = "(\w+)")?(?:, keys = "([^"]+)")?', source)]
            result["value"] = {"clients": int((re.search(r"^  clients = (\d+)", source, re.MULTILINE) or [0, 1])[1]),
                               "mods": re.findall(r'"(\./\w+)"', source) or {}, "steps": steps}
        elif kind == "step":
            status, value = re.search(rf"--step {field(command, 'step')} (\w+) ?(.*)", source).groups()
            if status == "crash":
                os._exit(1)
            if status == "exception":
                for text, frame in (("java.lang.NullPointerException: oh at A.b(null:-1).", "zombie.A.b(A.java:1)"),
                                    ("java.lang.NullPointerException: oh at A.b(null:-1).", "zombie.A.b(A.java:1)"),
                                    ("java.nio.file.NoSuchFileException: /m/media/AnimSets at C.", "java.base/D.e(F)"),
                                    ("se.krka.kahlua.vm.KahluaException: table 0x1 at BaseLib.", "se.krka.X.y(Z)"),
                                    ("java.lang.RuntimeException: attempted index: b of non-table: null at K.",
                                     "se.krka.kahlua.vm.KahluaThread.tableget(KahluaThread.java:1)")):
                    log(role, f"ERROR: x> Exception thrown\n\t{text}\n\tStack trace:\n\t\t{frame}\n\t\tmore")
                status = "passed"
            if value == "results":
                value = command[command.index("results = "):]
            if status == "passed":
                result["value"] = value
            else:
                result.update(status=status, message=value, trace="at check:12")
        elif kind == "run":
            if source == "slow":
                time.sleep(1)
            result.update({"value": source} if source != "bad" else {"status": "error", "message": "syntax"})
        elif kind == "screenshot":
            write(data / "Screenshots" / f"{field(command, 'name')}.png", {})
        write(folder / "out" / f"{number:06}.json", result)
        if kind == "quit":
            (data / "saved").touch()
            os._exit(0)
        number += 1


if __name__ == "__main__":
    threading.Thread(target=main, args=("client",), daemon=True).start()
    time.sleep(60)
