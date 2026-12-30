"""Joining, running Lua and test files, with stand-ins for the game and for the mod."""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

from helpers import PROJECT, PZSERVER, CommandTest

sys.path[:0] = [str(PROJECT), str(PZSERVER)]
from pzdev import keys  # noqa: E402
from pzdev.luatext import ascii_source, literal, quote, read_entries  # noqa: E402
from pzserver import Problem  # noqa: E402

TEST = """-- return { clients = 9 }
return {
  clients = %d, mods = { "./Alpha" },
  steps = {
    { on = "server", name = "first", run = function(t) return { clients = 3 } end },
    { on = "%s", name = "second", run = function(t) end },
    { on = "server", name = "third", run = function(t) end },
  },
}
"""


# Runs the command without a container. The image exists once it was built.
PODMAN = """#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
with open(os.environ["PODMAN_LOG"], "a") as log:
    print(*args, sep="\\n", file=log)
built = os.environ["PODMAN_LOG"] + ".built"
if args[0] == "image":
    sys.exit(not os.path.exists(built))
if args[0] == "build":
    assert os.path.exists(args[-1] + "/Containerfile")
    open(built, "w").close()
    sys.exit()
env = dict(arg[6:].split("=", 1) for arg in args if arg.startswith("--env="))
command = args[next(n for n, arg in enumerate(args) if arg.startswith("localhost/pz-dev:")) + 1:]
os.execvpe(command[0], command, {**os.environ, **env})
"""


class LuaTextTest(unittest.TestCase):
    VALUE = {"a b": [1, 2.5, "é\n\"\\1", True, {"x": 1e300, "gone": None}], "火": {}}

    def test_quoting(self):
        self.assertEqual(quote("é\n"), '"\\195\\169\\010"')
        self.assertEqual(ascii_source("a = 'é' -- x"), "a = '\\195\\169' -- x")
        self.assertTrue(literal(self.VALUE).isascii())

    @unittest.skipUnless(shutil.which("lua"), "needs lua")
    def test_lua_reads_it(self):
        code = f'v = {literal(self.VALUE)} io.write(v["a b"][3], type(v["火"]), tostring(v["a b"][5].gone))'
        self.assertEqual(subprocess.run(["lua", "-"], input=code.encode(), capture_output=True).stdout.decode(),
                         'é\n"\\1tablenil')

    def test_reading_entries(self):
        def read(text):
            return read_entries(text, ("clients", "mods"))
        self.assertEqual(read(TEST % (2, "x")), {"clients": 2, "mods": ["./Alpha"]})
        self.assertEqual(read("local f = function() return { clients = 5 } end\n--[==[ return { ]==]\n"
                              "return { mods = { 'a'; \"b\\\\x\", [=[c]]d]=] }, s = \"}\", clients = 2 };"),
                         {"mods": ["a", "b\\x", "c]]d"], "clients": 2})
        self.assertEqual(read("return { mods = {} }"), {"mods": []})
        for wrong in ("x = 1", "return { clients = N }", "return { clients = 1 + 1 }", "return { mods = { x } }",
                      "return { mods = { 'a' 'b' } }", "return { mods = 'a' }", "return { clients = 1"):
            with self.assertRaises(Problem, msg=wrong):
                read(wrong)


class KeysTest(unittest.TestCase):
    def test_parse(self):
        actions, seconds = keys.parse("down:Shift wait:0.5 key:; up:Shift")
        self.assertEqual(actions, ["down:Shift", "wait:0.5", "key:;", "up:Shift"])
        self.assertAlmostEqual(seconds, 1.1)
        for wrong, message in (("down:e", "not released"), ("up:e", "not down"), ("down:e down:e up:e", "already down"),
                               ("down:e key:e up:e", "already down"), ("key:E", "no such key"), ("key:", "no such key"),
                               ("key:ab", "no such key"), ("wait:61", "0 to 60"), ("wait:-1", "0 to 60"),
                               ("wait:nan", "0 to 60"), ("click:1,1", "only down"), (" ", "no keys")):
            with self.subTest(wrong), self.assertRaisesRegex(Problem, message):
                keys.parse(wrong)

    def test_the_image_knows_the_same_keys(self):
        text = (PROJECT / "pzdev/desktop_image/rfb.py").read_text()
        table = eval(text[text.index("KEYS = {") + 7:text.index("s = socket")])
        self.assertEqual(set(table), set(keys.NAMES))


class BridgeTest(CommandTest):
    def setUp(self):
        super().setUp()
        self.click = self.root / "click"
        self.write(self.click, f'#!/bin/bash\necho click >> "{self.root}/clicks"\n'
                               f'touch "{self.home}/$PZDEV_INSTANCE/data/clicked"\n')
        self.click.chmod(0o755)
        self.env = {"PZDEV_CLIENT": str(self.make_client_program()), "PZDEV_SERVER": str(self.make_server_program()),
                    "PZDEV_CLICK": f'"{self.click}"'}

    def run_it(self, *args, **more):
        return super().run_it(*args, **{**getattr(self, "env", {}), **more})

    def pair(self):
        self.run_it("create", "server", "srv1", "steam=off", "bridge=on")
        self.run_it("create", "client", "test1", "steam=off")
        for name in ("srv1", "test1"):
            self.addCleanup(self.run_it, "stop", name, "--force")

    def test_join_run_and_quit(self):
        self.pair()
        self.assertIn("not running", self.run_it("start", "test1", "--join", "srv1", code=1))
        self.assertIn("not ready", self.run_it("run", "srv1", "x", code=1))
        self.run_it("start", "srv1")
        self.assertIn("test1 is in the game", self.run_it("start", "test1", "--join", "srv1"))
        data = self.home / "test1/data"
        self.assertRegex((data / "joined-as").read_text(), "^test1 .{12,}$")
        self.assertIn("mod = pzdev-bridge,", (data / "mods/default.txt").read_text())
        self.assertTrue((data / "mods/reset-mods-42_00.txt").exists() and (data / "mods/pzdev-bridge/42").is_dir())
        self.assertRegex((self.home / "test1/client.log").read_text(), r"\+connect 127\.0\.0\.1:\d+\n")
        session = data / "mod_storage/pzdev-bridge/session.lua"
        self.assertEqual(session.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("accept_terms", session.read_text())
        for name in ("srv1", "test1"):
            self.assertEqual(self.run_it("run", name, "return 'é'"), "return 'é'\n".replace("é", "\\195\\169"))
        self.assertEqual(self.run_it("run", "srv1", "-", answer="from a pipe"), "from a pipe\n")
        self.assertIn("syntax", self.run_it("run", "srv1", "bad", code=1))
        self.run_it("stop", "test1")
        self.assertTrue((data / "saved").exists())
        self.assertFalse(session.exists())
        self.run_it("stop", "srv1")
        self.assertFalse((self.home / "srv1/data/mod_storage/pzdev-bridge/session.lua").exists())

    def test_failed_join(self):
        self.pair()
        self.run_it("start", "srv1")
        self.assertIn("Wrong password", self.run_it("start", "test1", "--join", "srv1", code=1,
                                                    FAKE_BRIDGE_MODE="refuse"))

    def test_bridge_is_a_setting(self):
        self.pair()
        ini = self.home / "srv1/data/Server/srv1.ini"
        self.assertIn("pzdev-bridge", ini.read_text())
        self.run_it("edit", "srv1", "ini.Public=true")
        self.assertIn("Public=false", self.run_it("start", "srv1", code=1))
        self.run_it("edit", "srv1", "bridge=off")
        self.assertNotIn("pzdev-bridge", ini.read_text())
        self.assertFalse((self.home / "srv1/data/mods/pzdev-bridge").exists())
        self.run_it("start", "srv1")
        self.assertIn("in the game's window", self.run_it("start", "test1", "--join", "srv1"))
        self.assertIn("real client", self.run_it("start", "main", "--join", "srv1", code=1))
        self.assertIn("real client", self.run_it("run", "main", "x", code=1))

    def run_test_file(self, clients=1, on="client1", steps="", code=0, args=(), **more):
        if not steps:
            steps = "--step 1 passed 5\n--step 2 exception\n--step 3 passed results\n"
        self.write(self.root / "t/Alpha/42/mod.info", "id=AlphaID\nname=A\n")
        self.write(self.root / "t/fire.lua", steps + TEST % (clients, on))
        output = self.run_it("test", "t/fire.lua", *args, code=code, **more)
        if code == 0:
            self.assertEqual([path.name for path in self.home.iterdir()], [])
        return output

    def test_file_passes(self):
        output = self.run_test_file(clients=2, on="client2")
        self.assertIn("passed: 3 of 3", output)
        self.assertIn("Java exception in client2 (2 times): java.lang.NullPointerException", output)
        self.assertNotIn("AnimSets", output)

    def test_results_go_to_later_steps(self):
        self.run_test_file(args=["--json"])
        output = json.loads(self.output)
        steps = output["tests"][0]["steps"]
        self.assertIn('["first"] = "5"', steps[2]["value"])
        self.assertEqual(steps[1]["warnings"], [
            {"instance": "client1", "exception": "java.lang.NullPointerException: oh at A.b(null:-1).", "count": 2}])

    def test_failure_keeps_the_instances(self):
        output = self.run_test_file(steps="--step 1 passed\n--step 2 failed expected 1, got 2\n", code=1)
        self.assertRegex(output, r"failed   second \(client1, .* s\): expected 1, got 2\n +at check:12")
        self.assertIn("skipped  third", output)
        names = re.findall(r"^  (test-\w+-\w+): ", output, re.MULTILINE)
        self.assertEqual(len(names), 2)
        self.assertTrue((self.home / names[1] / "data/Screenshots/failure.png").exists())
        self.assertNotIn("running", self.run_it("list"))
        self.run_it("delete", names[0], "-y")

    def test_exceptions_can_fail_a_step(self):
        output = self.run_test_file(code=1, FAKE_BRIDGE_MODE="strict")
        self.assertRegex(output, r"passed   first .*\n  failed   second .*: 2 Java exceptions\n +Java exception in client1")

    def test_keep_and_limits(self):
        self.run_it("limits", "clients=1")
        self.assertIn("the limit is 1", self.run_test_file(clients=2, code=2))
        self.assertEqual([path for path in [self.home] if path.exists()], [])
        self.run_it("limits", "servers=1")
        steps = "--step 1 passed\n--step 2 passed\n--step 3 passed\n"
        self.write(self.root / "t/Alpha/42/mod.info", "id=AlphaID\nname=A\n")
        self.write(self.root / "t/a.lua", steps + TEST % (1, "client1"))
        output = self.run_it("test", "t/a.lua", "t/a.lua", "--keep", "--as", "me", "--wait", "0", "--memory", "5g")
        self.assertEqual(output.count("passed: 3 of 3"), 2)
        self.assertEqual(self.run_it("list").count('kept for "me" since'), 4)
        self.assertIn("clients: 0 running", self.run_it("limits"))
        name = re.search(r"test-\w+-server", output)[0]
        self.assertIn("memory = 5g", self.run_it("edit", name))
        self.run_it("start", name)
        self.assertIn(f"{name} since", self.run_it("limits"))
        self.assertIn("No place became free", self.run_it("test", "t/a.lua", "--wait", "0", code=2))
        self.run_it("stop", name)

    START, STOP, STEP = ', action = "start"', ', action = "stop"', ", run = f"

    def run_steps(self, *steps, code=0, **more):
        lines = "".join(f'    {{ on = "{on}", name = "{name}"{rest} }},\n' for on, name, rest in steps)
        self.write(self.root / "t/a.lua", "--step 2 passed\n--step 5 exception\nreturn {\n  clients = 2,\n"
                                          f"  steps = {{\n{lines}  }},\n}}\n")
        return self.run_it("test", "t/a.lua", code=code, **more)

    def test_keys(self):
        command = self.root / "press"
        self.write(command, f'#!/bin/bash\necho "$PZDEV_INSTANCE $PZDEV_PID $*" >> "{self.root}/pressed"\n'
                            '[[ $* != *Escape* ]] || { echo "no window" >&2; exit 1; }\n')
        command.chmod(0o755)
        good, bad = ', action = "keys", keys = "down:Shift  key:e up:Shift"', ', action = "keys", keys = "key:Escape"'
        self.assertIn("only with --container", self.run_steps(("client1", "a", good), code=2))
        output = self.run_steps(("client2", "a", good), ("client1", "b", bad), code=1, PZDEV_KEYS=str(command))
        self.assertIn("passed   a (client2", output)
        self.assertRegex(output, r"error    b \(client1, .* s\): PZDEV_KEYS does not work: no window")
        self.assertRegex((self.root / "pressed").read_text(), r"^test-\w+-client2 \d+ down:Shift key:e up:Shift\n")

    def test_clients_start_and_stop(self):
        output = self.run_steps(("client2", "comes", self.START), ("client2", "is there", self.STEP),
                                ("client2", "leaves", self.STOP), ("client2", "is back", self.START),
                                ("client2", "still there", self.STEP), ("client1", "leaves too", self.STOP))
        self.assertIn("starting 1 client(s)", output)
        self.assertRegex(output, r"passed   leaves too \(client1, .* s\)\npassed: 6 of 6")
        self.assertIn("Java exception in client2 (2 times)", output)

    def test_steps_that_cannot_work(self):
        self.assertIn('"late" cannot work, because client1 is not running then',
                      self.run_steps(("client1", "leaves", self.STOP), ("client1", "late", self.STEP), code=2))
        self.assertIn('"again" cannot work, because client1 is already running then',
                      self.run_steps(("client1", "x", self.STEP), ("client1", "again", self.START), code=2))

    def test_container(self):
        self.write(self.root / "bin/podman", PODMAN)
        (self.root / "bin/podman").chmod(0o755)
        steps = "--step 1 passed\n--step 2 failed oh\n--step 3 passed\n"
        self.write(self.root / "a, b/Alpha/42/mod.info", "id=AlphaID\nname=A\n")
        self.write(self.root / "a, b/t.lua", steps + TEST % (1, "client1"))
        args = ("test", "a, b/t.lua", "--container", "--as", "my name", "--wait", "1")
        more = {"PATH": f"{self.root}/bin:{os.environ['PATH']}", "PZDEV_RENDER_NODE": "none", "PODMAN_LOG": f"{self.root}/log",
                "PZDEV_PICTURE": "touch"}
        output = self.run_it(*args, code=1, **more)
        self.assertIn("building the image", output)
        self.assertIn("failed   second (client1", output)
        self.assertEqual(self.run_it("list").count('kept for "my name"'), 2)
        log = (self.root / "log").read_text()
        self.assertIn(f'--mount="type=bind","src={self.root}/a, b/Alpha","dst={self.root}/a, b/Alpha","ro=true"', log)
        self.assertIn(f'--mount="type=bind","src={self.home}","dst={self.home}"\n', log)
        self.assertNotIn("--device", log)
        self.assertTrue(list(self.home.glob("*-client1/data/Screenshots/failure.png")))
        self.assertNotIn("building", self.run_it(*args, code=1, **more))
        self.assertIn("there is no /nowhere", self.run_it(*args, code=2, **{**more, "PZDEV_RENDER_NODE": "/nowhere"}))
        self.assertIn("needs podman", self.run_it(*args, code=2, PATH=str(self.root)))

    def test_crash_and_problems(self):
        self.assertIn("The game has ended", self.run_test_file(steps="--step 1 crash\n", code=1))
        self.assertIn("client3, which the test does not have", self.run_test_file(on="client3", code=2))
        self.assertIn("could not join", self.run_test_file(code=2, FAKE_BRIDGE_MODE="refuse"))
        self.write(self.root / "bad.lua", "return { mods = { './Nowhere' } }")
        self.assertIn("No such folder", self.run_it("test", "bad.lua", code=2))


if __name__ == "__main__":
    unittest.main()
