"""The text of a step with action = "keys", such as "down:Shift wait:0.1 key:e up:Shift". desktop_image/rfb.py runs it."""
import re

from pzserver import Problem

NAMES = ("Shift", "Ctrl", "Alt", "Tab", "Return", "Escape", "Space", "BackSpace", "Delete", "Up", "Down", "Left", "Right",
         *(f"F{number}" for number in range(1, 13)))
# On a US keyboard, without Shift.
CHARACTERS = "abcdefghijklmnopqrstuvwxyz0123456789`-=[]\\;',./"
LONGEST_WAIT = 60
# How long an action other than wait takes at most.
ACTION_SECONDS = 0.2


def parse(text):
    """(actions, seconds that they take). Every key has to be released, because the connection lets go of all at its end."""
    actions, seconds, down = text.split(), 0, []
    for action in actions:
        kind, _, value = action.partition(":")
        if kind == "wait":
            if not re.fullmatch(r"\d+(\.\d+)?", value, re.ASCII) or float(value) > LONGEST_WAIT:
                raise Problem(f"{action}: the time has to be a number of seconds from 0 to {LONGEST_WAIT}.")
            seconds += float(value)
            continue
        if kind not in ("down", "up", "key"):
            raise Problem(f"{action}: there are only down:KEY, up:KEY, key:KEY and wait:SECONDS.")
        if value not in NAMES and (len(value) != 1 or value not in CHARACTERS):
            raise Problem(f"{action}: there is no such key. There are: {' '.join(NAMES)} and the characters "
                          f"{CHARACTERS}")
        if (value in down) != (kind == "up"):
            raise Problem(f"{action}: the key is {'already' if value in down else 'not'} down then.")
        if kind == "down":
            down.append(value)
        elif kind == "up":
            down.remove(value)
        seconds += ACTION_SECONDS
    if not actions:
        raise Problem("there are no keys.")
    if down:
        raise Problem(f"{' and '.join(down)} not released. Every key has to go up in the same step.")
    return actions, seconds
