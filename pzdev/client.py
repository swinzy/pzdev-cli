"""The game's client as a process of the same user on the same machine (Linux)."""
import json
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

from pzserver import Problem

APP_ID = "108600"
LAUNCHER = "ProjectZomboid64"
STEAM_FOLDERS = ("~/.local/share/Steam", "~/.steam/steam", "~/.var/app/com.valvesoftware.Steam/.local/share/Steam")
# Test mods win over uploaded and subscribed copies; the game's own order is workshop,steam,mods.
TEST_FIRST = ("-modfolders", "mods,workshop,steam")
CHECK_SECONDS = 3
STOP_SECONDS = 30
POLL_SECONDS = 0.25


def steam_games():
    """The folders in which Steam installs games."""
    found = []
    for folder in (Path(name).expanduser() for name in STEAM_FOLDERS):
        try:
            text = (folder / "steamapps/libraryfolders.vdf").read_text("utf-8", errors="replace")
        except OSError:
            text = ""
        found += [folder, *(Path(path) for path in re.findall(r'"path"\s+"([^"]+)"', text))]
    return list(dict.fromkeys(folder / "steamapps/common" for folder in found))


def client_folder(path):
    """The folder with the client's launcher, inside or at this path; None if there is none."""
    return next((folder for folder in (path / "projectzomboid", path)
                 if (folder / LAUNCHER).is_file() and (folder / "projectzomboid.jar").is_file()), None)


def server_folder(path):
    return path if (path / LAUNCHER).is_file() and (path / "java/projectzomboid.jar").is_file() else None


def find_program(kind):
    """The game files that the user's variable names, or that Steam installed; None if there are none."""
    path = os.environ.get({"client": "PZDEV_CLIENT", "server": "PZDEV_SERVER"}[kind])
    if path:
        return check_program(kind, path)
    name, check = {"client": ("ProjectZomboid", client_folder),
                   "server": ("Project Zomboid Dedicated Server", server_folder)}[kind]
    return next((found for found in (check(games / name) for games in steam_games()) if found), None)


def _processes():
    """(pid, arguments, working folder) of the processes that this user can look into."""
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                args = [os.fsdecode(arg) for arg in (entry / "cmdline").read_bytes().split(b"\0")]
                yield int(entry.name), args, Path(os.readlink(entry / "cwd"))
            except OSError:
                pass


def _clients():
    """(pid, arguments, data folder) of the clients that run."""
    for pid, args, cwd in _processes():
        # The server install has a launcher with the same name, but its jar is somewhere else.
        if os.path.basename(args[0]) == LAUNCHER and (cwd / "projectzomboid.jar").exists():
            folder = next((arg.partition("=")[2] for arg in args if arg.startswith("-cachedir=")), None)
            yield pid, args, (cwd / (folder or Path.home() / "Zomboid")).resolve()


def is_steam_running():
    return any(os.path.basename(args[0]) == "steam" for _, args, _ in _processes())


class Client:
    """A client with its own data folder. program is None for the real client, which Steam starts."""

    def __init__(self, data, program=None, steam=True, memory=None, args=(), output=None):
        self.data, self.program = Path(data), Path(program) if program else None
        self.steam, self.memory, self.args, self.output = steam, memory, tuple(args), output
        self.log_path = self.data / "console.txt"
        self.pass_fds = ()  # open files that the game keeps open, see limits.py
        self.connect = None  # address of a server to join, for the next start
        self._child = None

    def pid(self):
        """Found by the data folder in the arguments, so a stale file cannot mislead."""
        if self._child:
            self._child.poll()  # otherwise a finished child stays in the process list
        return next((pid for pid, _, data in _clients() if data == self.data.resolve()), None)

    def is_running(self):
        return self.pid() is not None

    def start(self):
        if self.is_running():
            raise Problem("The client is already running.")
        if self.program is None:
            # Steam ignores the request without a message when a client that uses Steam already runs.
            if any("-nosteam" not in args for _, args, _ in _clients()):
                raise Problem("Another client that uses Steam is running, so Steam would not start the real one. "
                              "Quit it in the game, start main first, then the other client.")
            if not shutil.which("steam"):
                raise Problem("The command steam was not found. Start the game in Steam.")
            subprocess.Popen(["steam", "-applaunch", APP_ID], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return
        # Without Steam the launcher would ask Steam to start the game, and that would be the real client.
        if self.steam and not is_steam_running():
            raise Problem("Steam is not running. Start it first, or set steam=off for this client.")
        self._spawn()
        deadline = time.monotonic() + CHECK_SECONDS
        while time.monotonic() < deadline:
            if not self.is_running() and self._child.poll() is not None:
                text = self.output.read_text("utf-8", errors="replace")[-3000:]
                raise Problem(f"The client did not start. The end of its output:\n{text}")
            time.sleep(POLL_SECONDS)

    def command(self):
        java = [f"-Xmx{self.memory}"] if self.memory else []
        order = () if "-modfolders" in self.args else TEST_FIRST
        steam = () if self.steam else ("-nosteam",)
        connect = ("+connect", self.connect) if self.connect else ()
        return [str(self.program / LAUNCHER), *java, "--", f"-cachedir={self.data.resolve()}", *steam, *order,
                *self.args, *connect]

    def _spawn(self):
        # The same as in the game's projectzomboid.sh.
        libraries = [self.program / "natives", self.program, self.program / "jre64/lib", os.environ.get("LD_LIBRARY_PATH")]
        preload = [os.environ.get("LD_PRELOAD"), "libjsig.so", "libPZXInitThreads64.so"]
        environment = {**os.environ, "PATH": f"{self.program / 'jre64/bin'}:{os.environ.get('PATH', '')}",
                       "LD_LIBRARY_PATH": ":".join(str(part) for part in libraries if part),
                       "LD_PRELOAD": ":".join(part for part in preload if part), "XMODIFIERS": ""}
        self.data.mkdir(parents=True, exist_ok=True)
        try:
            with open(self.output, "wb") as output:
                self._child = subprocess.Popen(self.command(), cwd=self.program, env=environment, start_new_session=True,
                                               stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                               pass_fds=self.pass_fds)
        except OSError as error:
            raise Problem(f"Cannot start the client: {error}") from None

    def stop(self, force=False):
        """Ends the client. The game has no way to save when it is told to end from outside."""
        for number in (signal.SIGTERM, *((signal.SIGKILL,) if force else ())):
            pid = self.pid()
            if pid is None:
                return
            os.kill(pid, number)
            deadline = time.monotonic() + STOP_SECONDS
            while time.monotonic() < deadline:
                if not self.is_running():
                    return
                time.sleep(POLL_SECONDS)
        raise Problem("The client is still running." + ("" if force else " Use --force to end it."))

    def kill(self):
        """Ends the client at once, as a crash would."""
        pid = self.pid()
        if pid is not None:
            os.kill(pid, signal.SIGKILL)
        deadline = time.monotonic() + STOP_SECONDS
        while self.is_running():
            if time.monotonic() > deadline:
                raise Problem("The client's process cannot be ended.")
            time.sleep(POLL_SECONDS)


def check_program(kind, path):
    """The folder to store for a program=... that the user gave."""
    folder = Path(path).expanduser().absolute()
    found = client_folder(folder) if kind == "client" else server_folder(folder)
    if not found:
        raise Problem(f"No Project Zomboid {'client' if kind == 'client' else 'dedicated server'} in {folder}.")
    try:
        json.loads((found / f"{LAUNCHER}.json").read_text("utf-8"))
    except (OSError, ValueError) as error:
        raise Problem(f"The game files in {found} are not complete ({error}).") from None
    return found
