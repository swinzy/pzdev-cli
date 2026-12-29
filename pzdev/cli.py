"""The command pz-dev."""
import argparse
import json
import os
import shutil
import sys
import time
from collections import deque
from contextlib import ExitStack, nullcontext
from pathlib import Path

import pzserver
from pzserver import Problem, StartTimeout, redact

from . import __version__, container, instances, limits, play
from .console import confirm_delete, print_list, say, warn
from .eula import do_eula
from .fields import (FIELDS, IMAGES, TAGS, check_inside, check_value, content_changes, differences, find_mods, find_source,
                     image_file, info_file, is_project, mod_id, mod_values, mods_in, png_size, preview_problem,
                     read_field, workshop_values, write_field, write_file)
from .install import delete, find_installed, folders_with, install_publish, install_test, staged_folders
from .instances import MAIN, Instance
from .luatext import ascii_source
from .testrun import PASSED, TestFile, run_file

FOLLOW_SECONDS = 0.5
WAIT_HELP = "how long to wait if too many instances run (default: as long as it takes; 0: not at all)"

DESCRIPTION = """Manage Project Zomboid clients, test servers and mods in development.

An INSTANCE is a client or a server with its own saves, mods and settings. `main` is the real client (~/Zomboid).
A PATH is a project (with Contents/mods), a single mod, or a folder of mods. A relative PATH starts at
$PZDEV_SOURCE if that is set; ./PATH and ../PATH always start at the current folder."""

FIELDS_HELP = "fields:\n  " + "\n  ".join(FIELDS)


# Instances

def do_list(args):
    rows = []
    for name in instances.names():
        instance = Instance(name)
        pid = instance.control.pid()
        lock = instance.lock
        rows.append((name, instance.kind, f"running ({pid})" if pid else "stopped",
                     f"port {instance.settings['port']}" if instance.server else "",
                     f"locked by \"{lock['label']}\" since {lock['since']}" if lock
                     else f"kept{limits.owner(instance.kept)}" if instance.kept else ""))
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    for row in rows:
        say("  ".join(text.ljust(width) for text, width in zip(row, widths)).rstrip())


def split_settings(texts):
    pairs = [text.partition("=") for text in texts]
    for key, equals, _ in pairs:
        if not equals:
            raise Problem(f"Not KEY=VALUE: {key}")
    return [(key, value) for key, _, value in pairs]


def do_create(args):
    instance = instances.create(args.kind, args.instance, split_settings(args.settings))
    say(f"created {instance.kind} {instance.name}")
    show_settings(instance)


def show_settings(instance):
    say(f"  data = {instance.data}")
    for key in instances.SETTINGS[instance.kind]:
        value = instance.settings.get(key)
        if not instance.is_main:
            say(f"  {key} = {('on' if value else 'off') if isinstance(value, bool) else value or ''}")


def do_edit(args):
    instance = Instance(args.instance)
    if not args.settings:
        show_settings(instance)
        return
    with instance.changing(args.label):
        instance.edit(split_settings(args.settings))
    say(f"changed {args.instance}")


def do_delete(args):
    instance = Instance(args.instance)
    if instance.is_main:
        raise Problem("main is the real client. pz-dev does not delete it.")
    with instance.changing(args.label):
        if instance.control.is_running():
            raise Problem(f"{instance.name} is running. Stop it first.")
        confirm_delete([f"{instance.folder} ({instance.kind} {instance.name} with its saves, mods and settings)"],
                       args.yes)
        instance.delete()
    say("deleted")


# Start and stop

def do_start(args):
    instance = Instance(args.instance)
    if args.new_world or args.classpath or args.main or args.define:
        instance.check_kind("server")
    server = Instance(args.join) if args.join else None
    if server:
        play.check_join(instance, server)
    for path in args.classpath:
        if not path.exists():
            raise Problem(f"No such file or folder: {path}")
    if instance.is_main:  # does not count
        start(args, instance, None)
        return
    # Mistakes show before the waiting, and nobody else is kept out of the instance during it.
    instance.check_lock(args.label)
    if instance.control.is_running():
        raise Problem(f"{instance.name} is already running.")
    with limits.acquire({instance.name: instance.kind}, args.label, args.wait, say, bool(server)) as slots:
        slots.give(instance)
        start(args, instance, server)


def start(args, instance, server):
    with instance.changing(args.label):
        if not instance.server:
            if server:
                play.check_join(instance, server)  # it may have stopped during the waiting
                join_server(instance, server)
                return
            if instance.bridge:
                instance.bridge.close()
            instance.control.start()
            say("Asked Steam to start the game." if instance.is_main else f"started {instance.name}")
            return
        if instance.control.is_running():
            raise Problem("The server is already running.")
        instance.control.classpath = [path.resolve() for path in args.classpath]
        instance.control.main_class = args.main
        instance.control.java_args = [f"-D{define}" for define in args.define]
        if args.new_world:
            instance.delete_world()
        play.prepare_server(instance)
        password = instance.admin_password()
        say(f"Starting {instance.name} ...")
        may_download = instance.settings["steam"] and instance.server.mod_list().items
        try:
            with limits.downloading(instance.settings["program"], say) if may_download else nullcontext():
                instance.control.start(admin_password=password)
        except StartTimeout as problem:
            warn(problem)
            return
        say(f"started {instance.name} on port {instance.settings['port']}")
        if password:
            say(f"The password of the user admin is in {instance.password_path}")
        if instance.settings["bridge"]:
            play.wait_ready(instance)


def join_server(client, server):
    join = play.Join(client, server)
    join.start()
    say(f"started {client.name}")
    if not join.has_bridge:
        say(f"Finish joining {server.name} in the game's window. With bridge=on for {server.name}, "
            "pz-dev does it for you.")
        return
    play.wait_joined([join])
    say(f"{client.name} is in the game on {server.name}")


def do_stop(args):
    instance = Instance(args.instance)
    with instance.changing(args.label):
        if not instance.control.is_running():
            say(f"{instance.name} is not running")
            return
        if instance.is_main and not args.force:
            raise Problem("main is the real client. Quit it in the game, or use --force: "
                          "what is not saved is then lost.")
        ended = play.stop(instance, args.force)
        if ended and ended != "quit":
            warn(f"it was ended with {ended}; the last changes may not be saved.")
    say(f"stopped {instance.name}")


def do_kill(args):
    instance = Instance(args.instance)
    if instance.is_main:
        raise Problem("main is the real client. pz-dev does not simulate a crash of it.")
    with instance.changing(args.label):
        if not instance.control.is_running():
            raise Problem(f"{instance.name} is not running.")
        instance.control.kill()
        instance.bridge.close()
    say(f"killed {instance.name}; nothing was saved")


def do_send(args):
    instance = Instance(args.instance)
    instance.check_kind("server")
    with instance.changing(args.label):
        instance.control.send(" ".join(args.text))


def do_run(args):
    instance = Instance(args.instance)
    if instance.is_main:
        raise Problem("main is the real client. pz-dev does not run anything in it.")
    text = sys.stdin.read() if args.lua == "-" else args.lua
    with instance.changing(args.label):
        if not instance.bridge.is_ready_for("ready", "in_game"):
            how = ("Set bridge=on for it and start it" if instance.server
                   else "Start it with --join and a server that has bridge=on")
            raise Problem(f"{instance.name} is not ready for this. {how}.")
        result = instance.bridge.call("run", source=ascii_source(text))
    if result["status"] != PASSED:
        raise Problem("\n".join(filter(None, (result["message"], result["trace"]))))
    value = result["value"]
    if value is not None:
        say(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2))


def do_test(args):
    """Exit code: 0 passed, 1 a step was not passed, 2 a test could not be run."""
    def tell(text):
        print(text, file=sys.stderr if args.json else sys.stdout, flush=True)

    try:
        tests = [TestFile(path) for path in args.files]
        if args.container:
            options = [*(f"--{name}" for name in ("keep", "json") if getattr(args, name)), f"--memory={args.memory}",
                       *([f"--as={args.label}"] if args.label else []),
                       *([] if args.wait is None else [f"--wait={args.wait}"])]
            container.run(tests, options, lambda text: print(text, file=sys.stderr, flush=True))
    except Problem as problem:
        print(f"pz-dev: {problem}", file=sys.stderr)
        sys.exit(2)
    reports = []
    for test in tests:
        tell(test.path)
        reports.append(run_file(test, tell, is_kept=args.keep, by=args.label, minutes=args.wait, memory=args.memory))
        steps = reports[-1]["steps"]
        passed = sum(step["status"] == PASSED for step in steps)
        tell(f"{reports[-1]['status']}: {passed} of {len(steps)} steps passed")
        if reports[-1]["kept"]:
            tell("Kept; delete them with pz-dev delete:")
            for kept in reports[-1]["kept"]:
                tell(f"  {kept['instance']}: {kept['folder']}")
    if args.json:
        say(json.dumps({"tests": reports}, ensure_ascii=False, indent=2))
    sys.exit(max({"passed": 0, "failed": 1, "error": 2}[report["status"]] for report in reports))


def do_log(args):
    path = Instance(args.instance).control.log_path
    try:
        file = open(path, encoding="utf-8", errors="replace")
    except OSError as error:
        raise Problem(f"Cannot read the log {path}: {error.strerror}") from None
    with ExitStack() as stack:
        stack.callback(lambda: file.close())
        for line in deque(file, maxlen=args.lines):
            print(redact(line), end="")
        sys.stdout.flush()
        rest = ""
        while args.follow:
            rest += file.readline()
            if rest.endswith("\n"):
                print(redact(rest), end="", flush=True)
                rest = ""
                continue
            time.sleep(FOLLOW_SECONDS)
            try:
                status = os.stat(path)
            except FileNotFoundError:
                continue
            # A new start begins a new file, or empties this one.
            if status.st_ino != os.fstat(file.fileno()).st_ino or status.st_size < file.tell():
                file.close()
                file = open(path, encoding="utf-8", errors="replace")
                rest = ""


def do_limits(args):
    if args.settings:
        limits.change(split_settings(args.settings))
    slots, queue = limits.overview()
    for kind, limit in limits.read().items():
        used = [slot for slot in slots if slot["kind"] == kind]
        say("\n  ".join([f"{kind}s: {len(used)} running, " + (f"at most {limit}" if limit else "no limit"),
                         *(f"{slot['instance']}{limits.owner(slot)}" for slot in used)]))
    print_list("waiting:", [f"{number}. {entry['instance']}{limits.owner(entry)}"
                            for number, entry in enumerate(queue, 1)])


# Locks

def do_lock(args):
    instance = Instance(args.instance)
    with instance.changing(None):
        instance.take_lock(args.text)
    say(f"locked {instance.name}; commands that change it now need: --as \"{args.text}\"")


def do_unlock(args):
    instance = Instance(args.instance)
    if not instance.lock:
        say(f"{instance.name} is not locked")
        return
    if not args.label and not args.force:
        raise Problem(f"{instance.name} is locked by \"{instance.lock['label']}\". Give the label with --as, "
                      "or use --force if nobody uses it any more.")
    with instance.changing(instance.lock["label"] if args.force else args.label):
        instance.release_lock()
    say(f"unlocked {instance.name}")


# Mods

def chosen(args):
    """The instances of -i, or the real client."""
    return [Instance(name) for name in dict.fromkeys(args.instance or [MAIN])]


def chosen_servers(args):
    if not args.instance:
        raise Problem("Choose a server with -i.")
    found = chosen(args)
    for instance in found:
        instance.check_kind("server")
    return found


def changing_all(stack, found, label):
    for instance in found:
        stack.enter_context(instance.changing(label))
        if instance.server:
            instance.server.check_stopped()


def do_mods_list(args):
    for instance in chosen(args):
        if instance.server:
            enabled = instance.server.mod_list()
            local = [mod.id for mod in instance.server.local_mods()]
            rows = [f"{name}{'' if name in local else ' (not a local mod)'}" for name in enabled.mods]
            rows += [f"{name} (disabled)" for name in local if name not in enabled.mods]
            rows += [f"Workshop item {item}" for item in enabled.items]
            say("\n  ".join([f"{instance.name}, in load order:", *(rows or ["none"])]))
            continue
        say("\n  ".join([f"{instance.name}, test ({instance.mods}):",
                         *([mod_id(mod) for mod in mods_in(instance.mods)] or ["none"])]))
        rows = []
        for folder, mods in staged_folders(instance.workshop):
            item = read_field(folder / "workshop.txt", "id")
            rows.append(f"{folder.name}: {', '.join(mod_id(mod) for mod in mods) or 'no mods'}"
                        + (f" (Workshop ID {item})" if item else ""))
        say("\n  ".join([f"{instance.name}, publish ({instance.workshop}):", *(rows or ["none"])]))


def do_mods_install(args):
    if not args.publish and (args.name or args.text or args.force):
        raise Problem("--name, --text and --force are only for --publish.")
    if args.publish and len(args.paths) > 1:
        raise Problem("Install one project at a time with --publish.")
    if len(args.paths) == 1 and args.paths[0].isdecimal() and not Path(args.paths[0]).is_dir():
        try:
            find_source(args.paths[0])
        except Problem:
            raise Problem(f"No such folder: {args.paths[0]}. For a Workshop item use: pz-dev mods add") from None
    sources = [find_source(text) for text in args.paths]
    found = chosen(args)
    if args.publish:
        for instance in found:
            instance.check_kind("client")
    with ExitStack() as stack:
        changing_all(stack, found, args.label)
        # Mistakes show before anything is copied.
        for source in sources:
            find_mods(source)
            for instance in found:
                if instance.server:
                    instance.server.plan_local(instance.server.mod_list(), source)
        for instance in found:
            if len(found) > 1:
                say(f"{instance.name}:")
            if args.publish:
                install_publish(instance, sources[0], args.name, args.text, args.force)
            elif instance.server:
                for source in sources:
                    instance.server.add_local(source)
                    for mod in pzserver.find_mods(source):
                        say(f"installed {mod.id} -> {instance.mods / mod.folder.name}")
                warn_requirements(instance)
            else:
                install_test(instance, sources)


def warn_requirements(instance):
    for name, needed in instance.server.missing_requirements():
        warn(f"{name} requires {needed}, which is not enabled on {instance.name}.")


def do_mods_remove(args):
    found, to_delete = chosen(args), []
    is_test = args.test or not args.publish
    with ExitStack() as stack:
        changing_all(stack, found, args.label)
        for instance in found:
            if instance.server:
                if args.publish:
                    instance.check_kind("client")
                _, local = instance.server.plan_remove(instance.server.mod_list(), args.mods)
                to_delete += [(mod.folder, "test") for mod in local]
                continue
            for wanted in args.mods:
                matches = find_installed(instance, wanted, is_test, args.publish)
                if not matches:
                    other = find_installed(instance, wanted, not is_test, not args.publish)
                    raise Problem(f"Not installed in {instance.name}: {wanted}"
                                  + (f". It is there with --{'publish' if is_test else 'test'}." if other else ""))
                to_delete += [match for match in matches if match not in to_delete]
        if to_delete:
            confirm_delete([f"{path} ({note})" for path, note in to_delete], args.yes)
        for instance in found:
            if instance.server:
                instance.server.remove(*args.mods)
        for path, _ in to_delete:
            delete(path)
    say("removed")


def do_mods_add(args):
    item, ids = args.item, args.mods
    if not (item.isascii() and item.isdecimal()):
        raise Problem(f"Not a Workshop ID: {item}. For a folder use: pz-dev mods install")
    found = chosen_servers(args)
    with ExitStack() as stack:
        changing_all(stack, found, args.label)
        for instance in found:
            instance.server.add_workshop(item, ids)
            say(f"added Workshop item {item} to {instance.name}")
            if not instance.settings["steam"]:
                warn(f"{instance.name} runs without Steam (steam=off), so it cannot download Workshop items.")


def do_mods_change(args):
    """enable, disable and order."""
    found = chosen_servers(args)
    with ExitStack() as stack:
        changing_all(stack, found, args.label)
        for instance in found:
            server, old = instance.server, instance.server.mod_list()
            new = {"enable": server.plan_enable, "disable": server.plan_disable,
                   "order": server.plan_order}[args.command](old, args.mods)
            if new != old:
                server.save_mod_list(new, expected=old)
            say(f"{instance.name}, in load order: {', '.join(new.mods) or 'none'}")
            warn_requirements(instance)


# Texts and images of a mod

def find_target(args):
    """(folder, instance): a folder as for the other commands, or else a mod installed in an instance."""
    try:
        return find_source(args.target), None
    except Problem:
        instance = Instance(args.instance)
        found = [path for path, _ in find_installed(instance, args.target, True, not instance.server)]
        if not found:
            raise
    if len(found) > 1:
        raise Problem("Installed more than once, give one of these paths:\n  " + "\n  ".join(map(str, found)))
    return found[0], instance


def locate(args, source):
    """The project and the mod that the field needs; the one it does not need is None."""
    if args.field.startswith("workshop."):
        if not is_project(source):
            raise Problem(f"{args.field} needs a project with Contents/mods: {source}")
        return source, None
    mods = [mod for mod in find_mods(source) if not args.mod or args.mod in (mod.name, mod_id(mod))]
    if not mods:
        raise Problem(f"No mod {args.mod} in {source}.")
    if len(mods) > 1:
        raise Problem("Several mods, choose one with --mod: " + ", ".join(mod_id(mod) for mod in mods))
    return None, mods[0]


def do_mods_info(args):
    source, _ = find_target(args)
    mods = find_mods(source)

    def show_values(values):
        for field, value in values.items():
            say(f"  {field}: " + (value.replace("\n", "\n      ") or "(empty)"))

    def show_image(field, path):
        if not path:
            say(f"  {field}: (empty)")
        elif not path.is_file():
            say(f"  {field}: (missing) {path}")
        else:
            data = path.read_bytes()
            size = png_size(data)
            say(f"  {field}: {path} ({'x'.join(map(str, size)) if size else 'not a PNG'}, {len(data) / 1024:.0f} KB)")

    say(source)
    if is_project(source):
        show_values(workshop_values(source))
        show_image("workshop.preview", source / "preview.png")
    for mod in mods:
        say(f"{mod_id(mod)} ({info_file(mod)})")
        show_values(mod_values(mod))
        for field in ("mod.poster", "mod.icon"):
            show_image(field, image_file(source, mod, field))
    instance = Instance(args.instance)
    if is_project(source) and not instance.server:
        for folder in folders_with(mods, instance.workshop):
            if not folder.samefile(source):
                changed = content_changes(source, folder)
                if (source / "workshop.txt").is_file() and (folder / "workshop.txt").is_file():
                    changed += differences(workshop_values(folder), workshop_values(source))
                print_list(f"Differs from {folder} (installed -> project):", changed)


def do_mods_get(args):
    project, mod = locate(args, find_target(args)[0])
    area, key = args.field.split(".")
    if args.field in IMAGES:
        path = image_file(project, mod, args.field)
        if not path or not path.is_file():
            raise Problem(f"No image for {args.field}" + (f": {path}" if path else "."))
        if mod:
            check_inside(path, mod)
        if sys.stdout.isatty():
            raise Problem(f"{args.field} is an image, send it to a file or pipe: pz-dev mods get ... > image.png")
        with open(path, "rb") as file:
            shutil.copyfileobj(file, sys.stdout.buffer)
        sys.stdout.buffer.flush()
        return
    value = read_field(project / "workshop.txt" if area == "workshop" else info_file(mod), key)
    if value:
        say(value)


def do_mods_set(args):
    source, instance = find_target(args)
    project, mod = locate(args, source)
    is_image = args.field in IMAGES
    if args.value is not None and is_image:
        raise Problem(f"{args.field} is an image, read it from a file or pipe: pz-dev mods set ... < image.png")
    if args.value is None and sys.stdin.isatty():
        raise Problem("Give a VALUE, or read it from a file or pipe.")
    data = sys.stdin.buffer.read() if args.value is None else None
    with ExitStack() as stack:
        if instance:
            stack.enter_context(instance.changing(args.label))
        if is_image:
            path = set_image(project, mod, args.field, data)
        else:
            path = set_text(project, mod, args.field, args.value, data)
    say(f"changed {args.field} in {path}")


def set_image(project, mod, field, data):
    if not png_size(data):
        raise Problem("Not a PNG image.")
    if field == "workshop.preview":
        problem = preview_problem(data)
        if problem:
            raise Problem(f"The game would refuse this: {problem}")
    path = image_file(project, mod, field)
    if path:
        if mod:
            check_inside(path, mod)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_file(path, data)
        return path
    key = field.removeprefix("mod.")
    path = info_file(mod).parent / f"{key}.png"
    if path.exists() or path.is_symlink():
        raise Problem(f"mod.info names no {key}, but this file exists: {path}")
    write_file(path, data)
    write_field(info_file(mod), key, [path.name])
    return path


def set_text(project, mod, field, value, data):
    area, key = field.split(".")
    if value is None:
        try:
            value = data.decode("utf-8-sig").replace("\r\n", "\n").rstrip("\n")
        except UnicodeDecodeError:
            raise Problem("The text is not UTF-8.") from None
    value = check_value(field, value)
    path = project / "workshop.txt" if area == "workshop" else info_file(mod)
    if field == "workshop.tags":
        unknown = [tag for tag in value.split(";") if tag and tag not in TAGS]
        if unknown:
            warn(f"not one of the game's tags: {', '.join(unknown)}")
    if field == "mod.id" and value != read_field(path, key):
        warn("a published mod must keep its ID: saves and servers refer to it")
    # An empty 'require=' line would be a dependency without a name, so in mod.info the line goes away.
    write_field(path, key, value.split("\n") if value or area == "workshop" else [])
    return path


# The command line

def positive(text):
    number = int(text)
    if number < 0:
        raise ValueError
    return number


def minutes(text):
    number = float(text)
    if not 0 <= number < 1e6:
        raise ValueError
    return number


def parser():
    top = argparse.ArgumentParser(prog="pz-dev", description=DESCRIPTION,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    top.add_argument("--version", action="version",
                     version=f"pz-dev {__version__} (pz-server {pzserver.__version__})")
    groups = top.add_subparsers(dest="group", required=True, metavar="COMMAND")

    def add(where, name, action, text, instance=None, is_change=False, **options):
        """instance: "one" is an argument, "many" and "main" are -i."""
        command = where.add_parser(name, help=text, description=text[0].upper() + text[1:] + ".", **options)
        command.set_defaults(action=action)
        if instance == "one":
            command.add_argument("instance", metavar="INSTANCE")
        elif instance == "many":
            command.add_argument("-i", "--instance", action="append", metavar="INSTANCE",
                                 help="which instance; can be given several times")
        elif instance == "main":
            command.add_argument("-i", "--instance", default=MAIN, metavar="INSTANCE",
                                 help="where to look for an installed mod (default: main)")
        if is_change:
            command.add_argument("--as", dest="label", metavar="LABEL", help="the label of your lock")
        return command

    add(groups, "list", do_list, "show all instances")
    create = add(groups, "create", do_create, "create an instance")
    create.add_argument("kind", choices=instances.KINDS)
    create.add_argument("instance", metavar="INSTANCE")
    edit = add(groups, "edit", do_edit, "show or change the settings of an instance", "one", True)
    for command in (create, edit):
        command.add_argument("settings", nargs="*", metavar="KEY=VALUE",
                             help="client: program steam memory args; server: program steam memory port bridge ini.NAME "
                                  "sandbox.NAME sandbox=FILE")
    add(groups, "delete", do_delete, "delete an instance with its saves and mods", "one", True).add_argument(
        "-y", "--yes", action="store_true", help="do not ask")
    start = add(groups, "start", do_start, "start an instance", "one", True)
    start.add_argument("--wait", type=minutes, metavar="MINUTES", help=WAIT_HELP)
    start.add_argument("--join", metavar="SERVER", help="only for a client: join this instance")
    server_only = start.add_argument_group("only for a server, and only for this start")
    server_only.add_argument("--new-world", action="store_true",
                             help="delete the old world first; settings, mods and accounts stay")
    server_only.add_argument("--classpath", type=Path, action="append", default=[], metavar="PATH",
                             help="Java classes to use before the game's; can be given several times")
    server_only.add_argument("--main", metavar="CLASS",
                             help="Java class to start; it has to call zombie.network.GameServer.main")
    server_only.add_argument("-D", dest="define", action="append", default=[], metavar="KEY=VALUE",
                             help="Java system property; can be given several times")
    add(groups, "stop", do_stop, "stop an instance; a client saves only with the bridge", "one", True).add_argument(
        "--force", action="store_true", help="end it if it does not stop by itself")
    add(groups, "kill", do_kill, "end an instance at once without saving, like a crash", "one", True)
    add(groups, "send", do_send, "send a command to a server's console", "one", True).add_argument("text", nargs="+")
    add(groups, "run", do_run, "run Lua inside an instance that has the bridge", "one", True).add_argument(
        "lua", metavar="LUA", help="Lua text, such as 'return getPlayer():getX()'; - reads it from a pipe")
    test = add(groups, "test", do_test, "run test files, each with its own temporary server and clients")
    test.add_argument("files", nargs="+", metavar="FILE")
    test.add_argument("--keep", action="store_true", help="keep the server and the clients after a pass too")
    test.add_argument("--as", dest="label", metavar="LABEL", help="who you are, for others in the queue and in list")
    test.add_argument("--wait", type=minutes, metavar="MINUTES", help=WAIT_HELP)
    test.add_argument("--memory", type=instances.check_memory, default="4g", metavar="SIZE",
                      help="memory for the server, such as 8g (default: 4g)")
    test.add_argument("--container", action="store_true",
                      help="run in a podman container with its own desktop: no window, no clicks")
    test.add_argument("--json", action="store_true", help="print the results as JSON")
    log = add(groups, "log", do_log, "show the log of an instance", "one")
    log.add_argument("-n", "--lines", type=positive, default=50, help="how many lines (default: 50)")
    log.add_argument("-f", "--follow", action="store_true", help="keep showing new lines")
    limit = add(groups, "limits", do_limits, "show or set how many instances may run at once, and show the queue")
    limit.add_argument("settings", nargs="*", metavar="KEY=VALUE", help="servers=NUMBER clients=NUMBER; off: no limit")
    add(groups, "lock", do_lock, "let only commands with this label change an instance", "one").add_argument(
        "text", metavar="LABEL")
    add(groups, "unlock", do_unlock, "remove a lock", "one", True).add_argument(
        "--force", action="store_true", help="remove somebody else's lock")

    eula = add(groups, "eula", do_eula,
               "say whether scripts may accept the game's terms of service in test clients for you")
    eula.add_argument("answer", nargs="?", choices=("agree", "disagree"), help="without it, pz-dev asks you")
    eula.add_argument("--program", metavar="FOLDER", help="the client, if Steam did not install it")

    mods = groups.add_parser("mods", help="mods").add_subparsers(dest="command", required=True, metavar="COMMAND")
    add(mods, "list", do_mods_list, "show the installed mods", "many")
    install = add(mods, "install", do_mods_install, "install mods from a folder", "many", True)
    install.add_argument("paths", nargs="+", metavar="PATH")
    kind = install.add_mutually_exclusive_group()
    kind.add_argument("--test", action="store_true", help="for a test (default)")
    kind.add_argument("--publish", action="store_true", help="for the game's upload screen; clients only")
    install.add_argument("--name", help="with --publish: the folder in Workshop")
    install.add_argument("--text", action="store_true", help="with --publish: replace a workshop.txt that differs")
    install.add_argument("--force", action="store_true",
                         help="with --publish: install even if the game would refuse the upload")
    remove = add(mods, "remove", do_mods_remove, "remove installed mods", "many", True)
    remove.add_argument("mods", nargs="+", metavar="MOD", help="Mod ID or folder name")
    remove.add_argument("--test", action="store_true", help="the test copy (default)")
    remove.add_argument("--publish", action="store_true", help="the copy for uploading")
    remove.add_argument("-y", "--yes", action="store_true", help="do not ask")
    item = add(mods, "add", do_mods_add, "let a server download a Workshop item", "many", True)
    item.add_argument("item", metavar="WORKSHOP_ID")
    item.add_argument("mods", nargs="*", metavar="MOD_ID")
    for name, text in (("enable", "enable mods that are already on a server"),
                       ("disable", "disable mods, but keep them on the server"),
                       ("order", "load these mods first, in this order")):
        add(mods, name, do_mods_change, text, "many", True).add_argument("mods", nargs="+", metavar="MOD_ID")
    raw = {"epilog": FIELDS_HELP, "formatter_class": argparse.RawDescriptionHelpFormatter}
    add(mods, "info", do_mods_info, "show title, tags, IDs, images and so on", "main").add_argument(
        "target", metavar="PATH|MOD")
    for name, action, text in (("get", do_mods_get, "print one field, or send an image to a pipe or file"),
                               ("set", do_mods_set, "change one field")):
        command = add(mods, name, action, text, "main", name == "set", **raw)
        command.add_argument("target", metavar="PATH|MOD")
        command.add_argument("field", metavar="FIELD", choices=FIELDS)
        if name == "set":
            command.add_argument("value", nargs="?", metavar="VALUE", help="without it, read from a pipe or file")
        command.add_argument("--mod", metavar="MOD", help="which mod, if there are several")
    return top


def run(argv=None):
    args = parser().parse_args(argv)
    try:
        args.action(args)
    except (Problem, shutil.Error) as problem:
        sys.exit(f"pz-dev: {problem}")
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except OSError as problem:
        sys.exit(f"pz-dev: {problem}")
