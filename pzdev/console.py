"""Messages for the user."""
import os
import sys

from pzserver import Problem


def say(text):
    print(text, flush=True)


def warn(text):
    is_colored = sys.stderr.isatty() and not os.environ.get("NO_COLOR")
    label = "\033[38;5;208mWarning:\033[0m" if is_colored else "Warning:"
    print(f"{label} {text}", file=sys.stderr, flush=True)


def print_list(title, lines):
    if lines:
        say("\n  ".join([title, *lines]))


def confirm_delete(lines, is_sure):
    """Shows what will be deleted and asks, unless the user has said yes already."""
    print_list("This will be deleted:", lines)
    if is_sure:
        return
    try:
        answer = input("Continue? [y/N] ")
    except EOFError:
        answer = ""
    if answer.strip().lower() not in ("y", "yes"):
        raise Problem("Nothing was deleted.")
