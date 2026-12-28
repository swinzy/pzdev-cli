"""The user's own statement about the game's terms of service, which every new client shows once.

Only do_eula writes it, and only for somebody at a terminal. Nothing else in pz-dev may write or assume it.
"""
import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from pzserver import Problem

from . import instances
from .client import check_program, find_program
from .console import say

TERMS_FILE = "media/lua/client/ISUI/ISTermsOfServiceUI.lua"
TERMS_URL = "https://projectzomboid.com/blog/support/terms-conditions/"
QUESTION = ("Have you read the game's terms of service, and do you agree that automatic scripts "
            "click \"Agree\" in test clients for you?")
STATEMENTS = {True: "I have read the game's terms of service, and I agree that automatic scripts click \"Agree\" "
                    "in test clients for me.",
              False: "I do not agree that automatic scripts click \"Agree\" in test clients for me."}


def config_path():
    folder = os.environ.get("XDG_CONFIG_HOME")
    return (Path(folder) if folder else Path.home() / ".config") / "pz-dev/eula.json"


def read():
    """{"agreed", "statement", "date", "terms_version"} or None if the user has not answered yet."""
    path = config_path()
    try:
        found = json.loads(path.read_text("utf-8"))
        if not isinstance(found["agreed"], bool):
            raise ValueError("agreed is neither true nor false")
        return {**{key: found[key] for key in ("agreed", "statement", "date")},
                "terms_version": found.get("terms_version")}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise Problem(f"Cannot read {path}: {error}. Answer again with: pz-dev eula agree | disagree") from None


def terms_version(program):
    """The version of the terms that this client shows. The game raises it when the terms change."""
    path = Path(program) / TERMS_FILE
    try:
        return int(re.search(r"^local TERMS_OF_SERVICE_VERSION = (\d+)", path.read_text("utf-8"), re.MULTILINE)[1])
    except (OSError, ValueError, TypeError) as error:
        raise Problem(f"Cannot find the version of the terms of service in {path} ({error}).") from None


def is_agreed(program):
    """Whether the user has agreed to the terms that this client shows. An answer to other terms does not count."""
    found = read()
    return bool(found and found["agreed"] and found["terms_version"] == terms_version(program))


def _find_client(path):
    """The client whose terms the user answers to."""
    if path:
        return check_program("client", path)
    found = find_program("client")
    if found:
        return found
    for name in instances.names():
        settings = instances.Instance(name).settings
        if settings["kind"] == "client" and settings.get("program"):
            return Path(settings["program"])
    raise Problem("The game was not found, so it is not clear which terms you agree to. "
                  "Give its folder with --program FOLDER.")


def _write(is_agreed_now, version=None):
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    values = {"agreed": is_agreed_now, "statement": STATEMENTS[is_agreed_now],
              "terms_version": version, "date": datetime.now().astimezone().isoformat(timespec="seconds")}
    handle, temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        file.write(json.dumps(values, indent=2) + "\n")
    os.replace(temp, path)
    say(f"saved in {path}:\n  {values['date']}  {values['statement']}")


def do_eula(args):
    is_person = sys.stdin.isatty() and sys.stdout.isatty()
    if args.answer == "disagree":
        _write(False)
        return
    if not is_person:
        raise Problem("Only you can agree, so this has to be typed in a terminal.")
    version = terms_version(_find_client(args.program))
    if args.answer == "agree":
        _write(True, version)
        return
    found = read()
    if found:
        say(f"Your answer so far, from {found['date']}:\n  {found['statement']}")
        if found["agreed"] and found["terms_version"] != version:
            say("It is not for the terms that the game shows now, so it does not count.")
    say(f"Terms of service: {TERMS_URL}")
    try:
        answer = input(f"{QUESTION} (y/n) ").strip().lower()
    except EOFError:
        answer = ""
    if answer not in ("y", "yes", "n", "no"):
        raise Problem("Nothing was changed. Answer with y or n.")
    _write(answer.startswith("y"), version)
