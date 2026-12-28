"""Copies mods into a client: to its mods folder for a test, or to its Workshop folder for the upload screen."""
import os
import shutil
import tempfile
from pathlib import Path

import pzserver
from pzserver import Problem

from .console import print_list, say, warn
from .fields import (EXPECTED_MOD_KEYS, TEMP_PREFIX, content_changes, differences, find_mods, image_file, is_project,
                     mod_id, mod_values, mods_in, preview_problem, read_field, workshop_values)

# What the game's upload screen refuses.
FORBIDDEN = (".exe", ".dll", ".bat", ".app", ".dylib", ".sh", ".so", ".zip")
CONTENT_FOLDERS = {"mods", "buildings", "creative"}


def delete(path):
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def replace(source, target):
    """Copies first and swaps afterwards, so that a failed copy leaves the old one in place."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and os.path.samefile(source, target):
        raise Problem(f"Source and target are the same: {target}")
    temp = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX, dir=target.parent))
    try:
        new = temp / "new"
        if source.is_dir():
            shutil.copytree(source, new)
        else:
            shutil.copy2(source, new)
        if target.exists() or target.is_symlink():
            target.rename(temp / "old")
        try:
            new.rename(target)
        except OSError:
            if (temp / "old").exists():
                (temp / "old").rename(target)
            raise
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def staged_folders(root):
    """Workshop folders with the mods in them."""
    if not root.is_dir():
        return []
    folders = [f for f in sorted(root.iterdir()) if f.is_dir() and not f.name.startswith(".")]
    return [(f, mods_in(f / "Contents" / "mods")) for f in folders]


def folders_with(mods, root):
    """The Workshop folders that have one of these mods."""
    ids = {mod_id(mod) for mod in mods}
    return [folder for folder, staged in staged_folders(root) if ids & {mod_id(mod) for mod in staged}]


def pick_folder(mods, root, name):
    """The Workshop folder that has one of these mods already, or a new one named after the first mod."""
    if name:
        if "/" in name or name.startswith("."):
            raise Problem(f"Not a folder name: {name}")
        return root / name
    found = folders_with(mods, root)
    if len(found) > 1:
        raise Problem("Several Workshop folders have these mods, choose one with --name: "
                      + ", ".join(folder.name for folder in found))
    return found[0] if found else root / mods[0].name


def check_contents(contents):
    problems = []
    for entry in sorted(contents.iterdir()):
        if not entry.is_dir() or entry.name not in CONTENT_FOLDERS:
            problems.append(f"not allowed in Contents: {entry.name}")
    for entry in sorted((contents / "mods").iterdir()):
        if not entry.is_dir():
            problems.append(f"not allowed in Contents/mods: {entry.name}")
        elif not mod_id(entry):
            problems.append(f"no mod.info with an ID: {entry.name}")
    for file in sorted(contents.rglob("*")):
        if file.is_file() and file.name.endswith(FORBIDDEN) and not file.name.lower().endswith("pyramid.zip"):
            problems.append(f"file type not allowed: {file.relative_to(contents)}")
    return problems


def check_text(source, target, is_replacing, is_forced):
    """Refuses a project that belongs to another Workshop item, before anything is copied."""
    if not source.is_file() or not target.is_file():
        return
    old, new = read_field(target, "id"), read_field(source, "id")
    if old and old != new and (new or is_replacing):
        text = f"{target} has the Workshop ID {old}, but the project's has {new or 'none'}."
        if not is_forced:
            raise Problem(f"{text} Nothing was installed. Use --force to install anyway.")
        warn(text)


def update_text(source, target, is_replacing):
    """workshop.txt has the item's ID, and the game writes to it. The installed one is never lost silently."""
    if not source.is_file():
        return
    if target.is_file():
        if target.read_bytes() == source.read_bytes():
            return
        changed = differences(workshop_values(target.parent), workshop_values(source.parent))
        if not is_replacing:
            warn(f"kept {target}, which differs from the project's. Use --text to replace it.")
            print_list("Not applied (installed -> project):", changed)
            return
        print_list("Changed in workshop.txt:", changed)
    replace(source, target)
    say(f"copied workshop.txt (Workshop ID {read_field(target, 'id') or 'none yet'})")


def warn_empty(project):
    """Warns about everything that is empty in what the game would upload."""
    notes = {"workshop.id": "the game will create a new Workshop item", "workshop.visibility": "the game uses public"}
    for field, value in workshop_values(project).items():
        if not value.strip():
            warn(f"{field} is empty" + (f"; {notes[field]}" if field in notes else ""))
    mods = find_mods(project)
    for mod in mods:
        prefix = f"{mod_id(mod)}: " if len(mods) > 1 else ""
        values = mod_values(mod)
        for key in EXPECTED_MOD_KEYS:
            if not values[f"mod.{key}"].strip():
                warn(f"{prefix}mod.{key} is empty")
        for field in ("mod.poster", "mod.icon"):
            path = image_file(project, mod, field)
            if not path:
                warn(f"{prefix}{field} is empty")
            elif not path.is_file():
                warn(f"{prefix}{field}: no such file: {path}")


def install_test(instance, sources, is_quiet=False):
    """Copies the mods of these folders into the client's mods folder."""
    mods = [mod for source in sources for mod in find_mods(source)]
    if len({mod.name for mod in mods}) != len(mods):
        raise Problem("Two of these mods have the same folder name.")
    staged = {mod_id(mod): folder for folder, found in staged_folders(instance.workshop) for mod in found}
    for mod in mods:
        target = instance.mods / mod.name
        replace(mod, target)
        if not is_quiet:
            say(f"installed {mod_id(mod)} -> {target}")
    for mod in mods:
        found = pzserver.read_mod(mod)
        if found.build41_only:
            warn(f"{found.id} is for Build 41 only. Build 42 does not load it.")
        if found.id in staged and not instance.is_test_first:
            warn(f"the game uses {found.id} from {staged[found.id]} instead, so this copy has no effect.\n"
                 "         Install it with --publish to update that one, or remove that one with --publish.")
        for other in mods_in(instance.mods):
            if mod_id(other) == found.id and other.name != mod.name:
                warn(f"{found.id} is also in {other}; the game may use that copy.")


def install_publish(instance, source, name=None, is_replacing=False, is_forced=False):
    """Copies a project into the client's Workshop folder. Uploading is done in the game."""
    contents = source / "Contents"
    if not is_project(source):
        raise Problem(f"Not a project with Contents/mods: {source}")
    mods = find_mods(source)
    problems = check_contents(contents)
    preview = "preview.png is missing"
    if (source / "preview.png").is_file():
        preview = preview_problem((source / "preview.png").read_bytes())
    if preview:
        problems.append(preview)
    if problems:
        text = "the game would refuse to upload this:\n  " + "\n  ".join(problems)
        if not is_forced:
            raise Problem(f"{text}\nUse --force to install anyway.")
        warn(text)
    target = pick_folder(mods, instance.workshop, name)
    check_text(source / "workshop.txt", target / "workshop.txt", is_replacing, is_forced)
    changed = content_changes(source, target)
    replace(contents, target / "Contents")
    if (source / "preview.png").is_file():
        replace(source / "preview.png", target / "preview.png")
    elif (target / "preview.png").is_file():
        warn(f"kept the installed {target / 'preview.png'}")
    say(f"installed {', '.join(mod_id(mod) for mod in mods)} -> {target}")
    print_list("Changed since the last install:", changed)
    update_text(source / "workshop.txt", target / "workshop.txt", is_replacing)
    warn_empty(target)
    say("Upload it in the game: Workshop > Create and update items.")


def find_installed(instance, wanted, is_test, is_publish):
    """[(folder, note)] of the installed mods with this Mod ID or folder name."""
    found = []
    if is_test:
        found += [(mod, "test") for mod in mods_in(instance.mods) if wanted in (mod.name, mod_id(mod))]
    if is_publish:
        for folder, mods in staged_folders(instance.workshop):
            ids = [mod_id(mod) for mod in mods]
            if wanted == folder.name or wanted in ids:
                item = read_field(folder / "workshop.txt", "id")
                found.append((folder, f"publish: {', '.join(ids) or 'no mods'}"
                              + (f"; Workshop ID {item}" if item else "")))
    return found
