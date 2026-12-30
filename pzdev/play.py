"""Starting and stopping instances with the bridge, and letting a client join a server by itself."""
import os
import shlex
import subprocess
import time

from pzserver import Problem

from .bridge import enable_in_client, mod_folder, off_problem, off_reason
from .console import say, warn
from .eula import is_agreed
from .install import replace

ADDRESS = "127.0.0.1"
READY_SECONDS = 30
# From the start of the client until it is in the game, including what a person has to click.
JOIN_SECONDS = 300
CLICK_SECONDS = 1.5
POLL_SECONDS = 0.5
STOP_SECONDS = 30
QUIT_STATES = ("terms", "menu", "connecting", "creating", "in_game", "failed")
LOADED = "game loading took"


def run_for_client(command, client, *args, seconds=10):
    """Runs a command of the user that does something with the client's window."""
    subprocess.run([*shlex.split(command), *args], timeout=seconds, check=True,
                   env={**os.environ, "PZDEV_INSTANCE": client.name, "PZDEV_PID": str(client.control.pid())},
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def prepare_server(instance):
    """Before the start of a server, with or without the bridge."""
    if not instance.settings["bridge"]:
        instance.bridge.close()
        return
    ini = instance.server.ini()
    if "Public" not in ini or ini.get("Public").strip().lower() != "false":
        raise Problem(f"{instance.name} has bridge=on, which works only with ini.Public=false.")
    instance.install_bridge()  # always the version that fits this pz-dev
    instance.bridge.open("server", instance.name)


def wait_ready(instance):
    """After the start of a server with the bridge."""
    deadline = time.monotonic() + READY_SECONDS
    while not instance.bridge.is_ready_for("ready"):
        reason = off_reason(instance.control.read_log())
        if reason:
            raise Problem(off_problem(reason))
        if not instance.control.is_running():
            raise Problem(f"{instance.name} has ended.")
        if time.monotonic() > deadline:
            raise Problem(f"The mod pzdev-bridge does not answer on {instance.name}. See its log.")
        time.sleep(POLL_SECONDS)


def check_join(client, server):
    client.check_kind("client")
    server.check_kind("server")
    if client.is_main:
        raise Problem("main is the real client. Join with another one.")
    if client.settings["steam"] != server.settings["steam"]:
        raise Problem(f"{client.name} and {server.name} need the same setting for steam.")
    if not server.control.is_running():
        raise Problem(f"{server.name} is not running. Start it first.")


class Join:
    """Lets a client start and join a server. Several can go on at the same time: call poll() for each."""

    def __init__(self, client, server, seconds=JOIN_SECONDS):
        self.client, self.server, self.seconds = client, server, seconds
        self.address = f"{ADDRESS}:{server.settings['port']}"
        self.has_bridge = server.bridge.is_ready_for("ready")
        self._number = self._clicked = None
        self._told = set()

    def start(self):
        control, bridge = self.client.control, self.client.bridge
        if control.is_running():
            raise Problem(f"{self.client.name} is already running.")
        control.connect = self.address
        if self.has_bridge:
            with mod_folder() as folder:
                replace(folder, self.client.mods / folder.name)
            enable_in_client(self.client.data)
            bridge.open("client", self.client.name, self.address, is_agreed(control.program))
        else:
            bridge.close()
        self._started, self._started_at = time.monotonic(), time.time()
        control.start()

    def _tell(self, text):
        if text not in self._told:
            self._told.add(text)
            say(f"{self.client.name}: {text}")

    def _log(self):
        """The log of this start only: the game replaces the file a moment after it starts."""
        path = self.client.control.log_path
        try:
            return path.read_text("utf-8", errors="replace") if path.stat().st_mtime >= self._started_at else ""
        except FileNotFoundError:
            return ""

    def poll(self):
        """True once the client is in the game."""
        bridge = self.client.bridge
        is_running = self.client.control.is_running()
        state = bridge.state() or {"state": None, "reason": None}
        name, reason = state["state"], state["reason"]
        if name == "in_game":
            return self._number is None or bridge.result(self._number) is not None
        log = self._log()
        if name == "failed":
            raise Problem(f"{self.client.name} could not join: {reason}")
        if name == "off" or (name is None and off_reason(log)):
            raise Problem(f"{self.client.name}: {off_problem(reason or off_reason(log))}")
        if not is_running:
            raise Problem(f"{self.client.name} has ended before it was in the game.")
        if time.monotonic() - self._started > self.seconds:
            raise Problem(f"{self.client.name} was not in the game after {self.seconds:g} seconds"
                          f" (last state: {name or 'none'}).")
        if name == "terms":
            self._tell("shows the game's terms of service. Answer them there, or see: pz-dev eula")
        elif name == "menu" and self._number is None:
            self._number = bridge.send("join", username=self.client.name, password=self.client.account_password(),
                                       timeout=self.seconds)
        elif name == "loading" and LOADED in log:
            self._click()
        return False

    def _click(self):
        """The game wants a real click before it begins; no mod can do that."""
        command = os.environ.get("PZDEV_CLICK")
        if not command:
            self._tell("is loaded. Click into its window to start.")
            return
        if self._clicked and time.monotonic() - self._clicked < CLICK_SECONDS:
            return
        self._clicked = time.monotonic()
        try:
            run_for_client(command, self.client)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            if "click" not in self._told:
                self._told.add("click")
                warn(f"PZDEV_CLICK does not work: {error}")


def wait_joined(joins):
    waiting = list(joins)
    while waiting:
        waiting = [join for join in waiting if not join.poll()]
        if waiting:
            time.sleep(POLL_SECONDS)


def quit_client(client, seconds=STOP_SECONDS):
    """A client with the bridge quits by itself, which saves."""
    client.bridge.call("quit", seconds=0)
    deadline = time.monotonic() + seconds
    while client.control.is_running():
        if time.monotonic() > deadline:
            raise Problem(f"{client.name} has not quit after {seconds:g} seconds.")
        time.sleep(POLL_SECONDS)


def stop(instance, force=False):
    """Returns what ended a server, see Process.stop."""
    if instance.bridge and not instance.server and instance.bridge.is_ready_for(*QUIT_STATES):
        try:
            quit_client(instance)
        except Problem:
            pass  # then it is ended from outside
    ended = instance.control.stop(force=force)
    if instance.bridge:
        instance.bridge.close()
    return ended
