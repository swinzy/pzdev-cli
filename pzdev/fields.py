"""The texts and images of a mod: workshop.txt, mod.info, preview.png and the images that mod.info names."""
import os
import re
import shutil
import struct
from pathlib import Path

import pzserver
from pzserver import Problem

MAX_PREVIEW_BYTES = 1024000
TEMP_PREFIX = ".pz-dev-"
WORKSHOP_KEYS = ("title", "description", "tags", "visibility", "id")
MOD_KEYS = ("name", "id", "description", "author", "modversion", "versionMin", "versionMax", "url", "category",
            "require", "incompatible", "loadModAfter", "loadModBefore")
IMAGES = ("workshop.preview", "mod.poster", "mod.icon")
FIELDS = (*(f"workshop.{key}" for key in WORKSHOP_KEYS), *(f"mod.{key}" for key in MOD_KEYS), *IMAGES)
# Publishing warns when one of these is empty. The other fields are only for mods that need them.
EXPECTED_MOD_KEYS = ("name", "description", "author", "modversion", "versionMin")
VISIBILITIES = ("public", "friendsOnly", "private", "unlisted")
# From the game's media/WorkshopTags.txt (42.23.0).
TAGS = {"Build 40", "Build 41", "Build 42", "Animals", "Audio", "Balance", "Building", "Clothing/Armor", "Farming",
        "Food", "Framework", "Hardmode", "Interface", "Items", "Language/Translation", "Literature", "Map",
        "Military", "Misc", "Models", "Multiplayer", "Pop Culture", "Realistic", "Silly/Fun", "Skills", "Textures",
        "Traits", "Vehicles", "QoL", "WIP"}
# The game looks for these anywhere in a line of mod.info, in this order, and takes the first that fits.
GAME_KEY_ORDER = ("name", "poster", "description", "require", "incompatible", "loadModAfter", "loadModBefore",
                  "author", "modversion", "icon", "category", "url", "pack", "tiledef")


def info_file(folder):
    """The mod.info that the game reads, or None if the folder is not a mod."""
    mod = pzserver.read_mod(folder)
    return mod.info_path if mod else None


def mod_id(folder):
    mod = pzserver.read_mod(folder)
    return mod.id if mod else None


def mods_in(folder):
    """The folders of the mods in a folder of mods."""
    return [mod.folder for mod in pzserver.find_mods(folder)] if folder.is_dir() else []


def find_mods(source):
    """The folders of the mods in a project, a single mod, or a folder of mods."""
    mods = [mod.folder for mod in pzserver.find_mods(source)]
    if not mods:
        raise Problem(f"No mods in {source}.")
    return mods


def find_source(text, here=None):
    """The folder of a PATH. here: where ./ and ../ start, if not at the current folder."""
    path = Path(text).expanduser()
    prefix = os.environ.get("PZDEV_SOURCE")
    is_relative = text.split("/")[0] in (".", "..")
    if is_relative and here:
        path = here / path
    elif prefix and not is_relative:
        path = Path(prefix).expanduser() / path
    path = Path(os.path.abspath(path))
    if not path.is_dir():
        raise Problem(f"No such folder: {path}" + ("" if prefix else " (PZDEV_SOURCE is not set)"))
    return path


def is_project(source):
    return (source / "Contents" / "mods").is_dir()


def read_field(path, key):
    """The value as the game puts it together from one or more lines; empty if there is none."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""
    values = [value.rstrip() for name, equals, value in (line.partition("=") for line in text.split("\n"))
              if equals and name.strip() == key]
    if key == "description":
        return ("\n" if path.name == "workshop.txt" else "").join(values)
    if key == "tags":
        return ";".join(value for value in values if value)
    return values[-1].strip() if values else ""


def write_file(path, data):
    path = path.resolve()
    temp = path.with_name(TEMP_PREFIX + path.name)
    try:
        temp.write_bytes(data)
        if path.exists():
            shutil.copymode(path, temp)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def write_field(path, key, values):
    """Replaces all lines of this key and keeps every other line as it is."""
    try:
        text = path.read_bytes().decode("utf-8") if path.exists() else "version=1\n"
    except UnicodeDecodeError:
        raise Problem(f"Not UTF-8, so not changed: {path}") from None
    end = "\r\n" if "\r\n" in text else "\n"
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    lines = [line.removesuffix("\r") for line in lines]
    old = [i for i, line in enumerate(lines) if "=" in line and line.partition("=")[0].strip() == key]
    position = old[0] if old else len(lines)
    lines = [line for i, line in enumerate(lines) if i not in old]
    lines[position:position] = [f"{key}={value}" for value in values]
    write_file(path, "".join(line + end for line in lines).encode("utf-8"))


def image_file(project, mod, field):
    """Where the image is, or should be. None if mod.info does not name one."""
    if field == "workshop.preview":
        return project / "preview.png"
    info = info_file(mod)
    name = read_field(info, field.removeprefix("mod."))
    if not name:
        return None
    places = [info.parent / name, mod / "common" / name]
    return next((place for place in places if place.is_file()), places[0])


def workshop_values(project):
    return {f"workshop.{key}": read_field(project / "workshop.txt", key) for key in WORKSHOP_KEYS}


def mod_values(mod):
    info = info_file(mod)
    return {f"mod.{key}": read_field(info, key) for key in MOD_KEYS}


def image_bytes(path):
    return path.read_bytes() if path and path.is_file() else b""


def shorten(value):
    line = " ".join(value.split())
    return (line[:57] + "..." if len(line) > 60 else line) or "(empty)"


def differences(old, new):
    """One line for each field that differs."""
    lines = []
    for field in new:
        if old[field] != new[field]:
            before, after = shorten(old[field]), shorten(new[field])
            is_long = field.endswith(".description") and old[field] and new[field]
            lines.append(f"{field}: text differs" if is_long or before == after else f"{field}: {before} -> {after}")
    return lines


def content_changes(project, target):
    """What this publish changes in mod.info and the images, compared with the installed copy."""
    if not (target / "Contents").is_dir():
        return []
    lines = []
    old_mods = {mod_id(mod): mod for mod in mods_in(target / "Contents" / "mods")}
    new_mods = {mod_id(mod): mod for mod in find_mods(project)}
    lines += [f"mod added: {found}" for found in new_mods if found not in old_mods]
    lines += [f"mod removed: {found}" for found in old_mods if found not in new_mods]
    for found, new in new_mods.items():
        if found in old_mods:
            old = old_mods[found]
            changed = differences(mod_values(old), mod_values(new))
            changed += [f"{field}: image differs" for field in ("mod.poster", "mod.icon")
                        if image_bytes(image_file(target, old, field)) != image_bytes(image_file(project, new, field))]
            lines += [f"{found}: {line}" if len(new_mods) > 1 else line for line in changed]
    preview = image_bytes(project / "preview.png")
    if preview and preview != image_bytes(target / "preview.png"):
        lines.append("workshop.preview: image differs")
    return lines


def png_size(data):
    """Width and height, or None if it is not a PNG."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", data[16:24])


def preview_problem(data):
    if len(data) > MAX_PREVIEW_BYTES:
        return "preview.png is larger than 1000 KB"
    size = png_size(data)
    if not size:
        return "preview.png is not a PNG file"
    if size not in ((256, 256), (512, 512)):
        return "preview.png must be 256x256 or 512x512"
    return None


def check_inside(path, mod):
    """mod.info may come from anyone, so an image it names must not lead out of the mod."""
    if not path.resolve().is_relative_to(mod.resolve()):
        raise Problem(f"The image is outside the mod: {path}")


def check_value(field, value):
    """The value as it goes into the file. Refuses what the game would misread."""
    key = field.split(".")[1]
    if field == "workshop.description":
        return value
    if "\n" in value or "\r" in value:
        raise Problem(f"{field} must be a single line")
    value = value.strip()
    if field == "workshop.tags":
        tags = list(dict.fromkeys(tag.strip() for tag in value.split(";") if tag.strip()))
        return ";".join(tags)
    if field == "workshop.visibility" and value not in VISIBILITIES:
        raise Problem(f"workshop.visibility must be one of: {', '.join(VISIBILITIES)}")
    if field == "workshop.id" and not re.fullmatch("[0-9]*", value):
        raise Problem("workshop.id must be a number")
    if field == "mod.id" and (not value or re.search(r"[,;\\/]", value)):
        raise Problem("mod.id must not be empty or contain , ; \\ /")
    if field in ("mod.versionMin", "mod.versionMax") and value and not re.fullmatch(r"[0-9]+(\.[0-9]+){1,2}", value):
        raise Problem(f"{field} must look like 42.23.0")
    if field.startswith("mod."):
        end = GAME_KEY_ORDER.index(key) + 1 if key in GAME_KEY_ORDER else len(GAME_KEY_ORDER)
        for other in GAME_KEY_ORDER[:end]:
            if f"{other}=" in value:
                raise Problem(f"{field} must not contain '{other}=', the game would misread it")
    return value
