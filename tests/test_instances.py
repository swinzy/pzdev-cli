"""Instances, start and stop, and locks, with stand-ins for the game."""
import json
import os
import subprocess
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from helpers import PROJECT, CommandTest


class InstancesTest(CommandTest):
    def setUp(self):
        super().setUp()
        self.write(self.source / "proj/Contents/mods/Alpha/42/mod.info", "id=AlphaID\nname=A\n")
        self.write(self.source / "Beta/42/mod.info", "id=BetaID\nname=B\nrequire=\\AlphaID\n")

    def client(self, *settings):
        self.run_it("create", "client", "test1", f"program={self.make_client_program()}", "steam=off", *settings)
        self.addCleanup(self.run_it, "stop", "test1", "--force")

    def server(self, *settings):
        self.run_it("create", "server", "srv1", f"program={self.make_server_program()}", *settings)
        self.addCleanup(self.run_it, "stop", "srv1", "--force")

    def test_client_runs_with_its_own_data(self):
        self.client("memory=4g", "args=-debug")
        data = self.home / "test1/data"
        self.run_it("start", "test1")
        self.assertIn(f"args -Xmx4g -- -cachedir={data} -nosteam -modfolders mods,workshop,steam -debug",
                      (self.home / "test1/client.log").read_text())
        self.assertRegex(self.run_it("list"), r"main +client +stopped\ntest1 +client +running")
        self.assertIn("client log", self.run_it("log", "test1"))
        self.assertIn("already running", self.run_it("start", "test1", code=1))
        self.assertIn("is running", self.run_it("edit", "test1", "memory=2g", code=1))
        self.assertIn("is running", self.run_it("delete", "test1", "-y", code=1))
        self.run_it("stop", "test1")
        self.assertRegex(self.run_it("list"), r"test1 +client +stopped")
        self.assertIn("only for a server", self.run_it("send", "test1", "x", code=1))

    def test_client_start_problems(self):
        self.client()
        self.assertIn("did not start", self.run_it("start", "test1", code=1, FAKE_MODE="crash"))
        self.run_it("edit", "test1", "steam=on")
        # Nothing may be started: the launcher would open the real client through Steam.
        self.assertIn("Steam is not running", self.run_it("start", "test1", code=1))

    def test_main_starts_before_clients_with_steam(self):
        self.client()
        steam = self.root / "bin/steam"
        self.write(steam, f'#!/bin/bash\necho "$*" > "{self.root}/asked"\n')
        steam.chmod(0o755)
        path = f"{steam.parent}:{os.environ['PATH']}"
        folder = self.root / "client/projectzomboid"
        (self.root / "other").mkdir()
        other = subprocess.Popen([folder / "ProjectZomboid64", "--", f"-cachedir={self.root}/other"], cwd=folder,
                                 env={**os.environ, "FAKE_BRIDGE": PROJECT / "tests/fake_bridge.py"},
                                 stdout=subprocess.DEVNULL)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        time.sleep(0.5)
        self.assertIn("start main first", self.run_it("start", "main", code=1, PATH=path))
        self.assertFalse((self.root / "asked").exists())
        other.kill()
        other.wait()
        # A client without Steam is not in the way.
        self.run_it("start", "test1")
        self.assertIn("Asked Steam", self.run_it("start", "main", PATH=path))
        time.sleep(0.5)
        self.assertEqual((self.root / "asked").read_text(), "-applaunch 108600\n")

    def test_create_edit_delete(self):
        self.client()
        self.run_it("create", "client", "test1", code=1)
        self.run_it("create", "client", "main", code=1)
        self.run_it("create", "client", "../x", code=1)
        self.assertIn("not found", self.run_it("create", "client", "test2", code=1))
        for wrong in ("steam=yes", "memory=lots", "port=1", "args=-cachedir=/", "program=/nowhere", "memory"):
            self.run_it("edit", "test1", wrong, code=1)
            self.run_it("create", "client", "test2", f"program={self.root / 'client'}", wrong, code=1)
            self.assertFalse((self.home / "test2").exists())
        self.run_it("edit", "test1", "memory=2g")
        self.assertIn("memory = 2g", self.run_it("edit", "test1"))
        self.run_it("delete", "test1", answer="n\n", code=1)
        self.assertTrue((self.home / "test1").is_dir())
        self.run_it("delete", "main", "-y", code=1)
        self.run_it("create", "client", "test3", f"program={self.root / 'client'}")
        self.run_it("delete", "test3", answer="y\n")
        self.assertFalse((self.home / "test3").exists())

    def test_finds_the_games_in_steam(self):
        games = self.root / "library/steamapps/common"
        self.write(self.root / ".local/share/Steam/steamapps/libraryfolders.vdf", f'"path"\t\t"{self.root}/library"')
        games.mkdir(parents=True)
        (games / "ProjectZomboid").symlink_to(self.make_client_program())
        (games / "Project Zomboid Dedicated Server").symlink_to(self.make_server_program())
        self.assertIn(f"program = {games}/ProjectZomboid/projectzomboid", self.run_it("create", "client", "a"))
        self.assertIn("port = 16261", self.run_it("create", "server", "b"))
        self.assertIn("port = 16271", self.run_it("create", "server", "c"))

    def test_first_port(self):
        program = f"program={self.make_server_program()}"
        self.assertIn("port = 17261", self.run_it("create", "server", "a", program, PZDEV_PORT="17261"))
        self.assertIn("port = 17271", self.run_it("create", "server", "b", program, PZDEV_PORT="17261"))
        self.assertIn("PZDEV_PORT has to be", self.run_it("create", "server", "c", program, PZDEV_PORT="x", code=1))

    def test_ports_differ_when_made_at_the_same_time(self):
        program = self.make_server_program()
        with ThreadPoolExecutor() as pool:
            list(pool.map(lambda n: self.run_it("create", "server", f"s{n}", f"program={program}"), range(5)))
        ports = {json.loads(path.read_text())["port"] for path in self.home.glob("*/instance.json")}
        self.assertEqual(len(ports), 5)

    def test_locks(self):
        self.client()
        self.run_it("start", "test1")
        self.assertIn("somebody may be using it", self.run_it("lock", "test1", "me", code=1))
        self.run_it("stop", "test1")
        self.run_it("lock", "test1", "me")
        self.assertIn('locked by "me"', self.run_it("list"))
        for command in (["start", "test1"], ["edit", "test1", "memory=1g"], ["delete", "test1", "-y"],
                        ["stop", "test1"], ["lock", "test1", "you"], ["unlock", "test1"],
                        ["mods", "install", "proj", "-i", "test1"], ["mods", "remove", "AlphaID", "-y", "-i", "test1"]):
            self.assertIn('locked by "me"', self.run_it(*command, code=1))
        self.run_it("start", "test1", "--as", "you", code=1)
        self.assertRegex(self.run_it("list"), r"test1 +client +stopped")
        self.run_it("mods", "install", "proj", "-i", "test1", "--as", "me")
        self.run_it("mods", "set", "AlphaID", "mod.name", "X", "-i", "test1", code=1)
        self.run_it("mods", "set", "AlphaID", "mod.name", "X", "-i", "test1", "--as", "me")
        self.run_it("log", "test1")
        self.run_it("start", "test1", "--as", "me")
        self.run_it("stop", "test1", "--as", "me")
        self.run_it("unlock", "test1", "--as", "me")
        self.assertIn("not locked by", self.run_it("start", "test1", "--as", "me", code=1))
        self.run_it("lock", "test1", "me")
        self.run_it("unlock", "test1", "--force")
        self.run_it("lock", "main", "me")
        self.run_it("mods", "install", "proj", code=1)
        self.run_it("unlock", "main", "--as", "me")

    def test_server(self):
        self.server("ini.MaxPlayers=8")
        ini = self.home / "srv1/data/Server/srv1.ini"
        self.assertIn("MaxPlayers=8", ini.read_text())
        self.assertIn("password", self.run_it("start", "srv1"))
        password = (self.home / "srv1/admin-password")
        self.assertEqual(password.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(password.read_text().strip(), self.run_it("log", "srv1", "-n", "1000"))
        self.run_it("send", "srv1", "save", "all")
        self.assertIn("is running", self.run_it("edit", "srv1", "ini.PVP=true", code=1))
        self.assertIn("is running", self.run_it("mods", "install", "proj", "-i", "srv1", code=1))
        self.run_it("stop", "srv1")
        self.assertIn("command save all", self.run_it("log", "srv1"))
        self.run_it("edit", "srv1", "ini.MaxPlayers=9", "port=17000")
        self.assertIn("MaxPlayers=9", ini.read_text())
        self.assertIn("There is no Typo", self.run_it("edit", "srv1", "ini.Typo=9", "port=17002", code=1))
        self.assertEqual(json.loads((self.home / "srv1/instance.json").read_text())["port"], 17000)
        self.assertIn("Start the server once", self.run_it("edit", "srv1", "sandbox.Zombies=1", code=1))
        self.assertNotIn("password", self.run_it("start", "srv1"))

    def test_new_world_and_crash(self):
        self.server("ini.MaxPlayers=8")
        data = self.home / "srv1/data"
        world, ini = data / "Saves/Multiplayer/srv1/map.bin", data / "Server/srv1.ini"
        self.assertIn("not running", self.run_it("kill", "srv1", code=1))
        self.run_it("start", "srv1")
        self.write(world, "")
        self.assertIn("already running", self.run_it("start", "srv1", "--new-world", code=1))
        self.assertIn("nothing was saved", self.run_it("kill", "srv1"))
        self.assertNotIn("command quit", self.run_it("log", "srv1"))
        self.run_it("start", "srv1")
        self.assertTrue(world.exists())
        self.run_it("stop", "srv1")
        ini.write_text(ini.read_text() + "ResetID=5\n")
        self.run_it("mods", "install", "proj", "-i", "srv1")
        self.run_it("start", "srv1", "--new-world")
        self.assertFalse(world.exists())
        self.assertNotIn("ResetID=5\n", ini.read_text())
        self.assertIn("MaxPlayers=8", ini.read_text())
        self.assertTrue((data / "mods/Alpha").is_dir() and (data / "db/srv1.db").exists())

    def test_kill_client(self):
        self.client()
        for option in (["--new-world"], ["--main", "X"], ["-D", "a=b"], ["--classpath", "."]):
            self.assertIn("only for a server", self.run_it("start", "test1", *option, code=1))
        self.run_it("start", "test1")
        self.run_it("kill", "test1")
        self.assertRegex(self.run_it("list"), r"test1 +client +stopped")
        self.assertIn("real client", self.run_it("kill", "main", code=1))

    def test_java_options_count_for_one_start(self):
        self.server()
        (self.root / "classes").mkdir()
        self.assertIn("No such", self.run_it("start", "srv1", "--classpath", "nowhere", code=1))
        self.run_it("start", "srv1", "--classpath", "classes", "--main", "my.Hook", "-D", "a=b c", "-D", "d=e")
        log = self.run_it("log", "srv1", "-n", "1000")
        for part in ("-Da=b c -Dd=e -cp", f"{self.root}/classes:java/. my.Hook"):
            self.assertIn(part, log)
        self.assertRegex(self.run_it("list"), r"srv1 +server +running")
        self.run_it("stop", "srv1")
        self.run_it("start", "srv1")
        self.assertIn(" zombie.network.GameServer ", self.run_it("log", "srv1", "-n", "1000"))

    def test_sandbox_file(self):
        self.write(self.root / "box.lua", "SandboxVars = {\n    VERSION = 6,\n    Zombies = 4,\n}\n")
        self.write(self.root / "broken.lua", "nonsense")
        self.server("sandbox=box.lua")
        target = self.home / "srv1/data/Server/srv1_SandboxVars.lua"
        self.assertEqual(target.read_text(), (self.root / "box.lua").read_text())
        self.run_it("edit", "srv1", "sandbox.Zombies=1")
        for wrong in ("broken.lua", "nowhere.lua"):
            self.run_it("edit", "srv1", f"sandbox={wrong}", code=1)
        self.assertIn("Zombies = 1,", target.read_text())
        self.run_it("edit", "srv1", "sandbox=box.lua", "sandbox.Zombies=2")
        self.assertIn("Zombies = 2,", target.read_text())
        self.assertIn("Zombies = 4,", (self.root / "box.lua").read_text())

    def test_mods_of_several_instances(self):
        self.server()
        self.client()
        both = ("-i", "srv1", "-i", "test1")
        self.assertIn("requires AlphaID", self.run_it("mods", "install", "Beta", *both))
        self.assertNotIn("requires", self.run_it("mods", "install", "proj", *both))
        output = self.run_it("mods", "order", "AlphaID", "-i", "srv1")
        self.assertIn("in load order: AlphaID, BetaID", output)
        self.run_it("mods", "disable", "BetaID", "-i", "srv1")
        self.assertIn("BetaID (disabled)", self.run_it("mods", "list", *both))
        self.run_it("mods", "enable", "BetaID", "-i", "srv1")
        self.run_it("mods", "remove", "BetaID", "-y", *both)
        for name in ("srv1", "test1"):
            self.assertEqual([p.name for p in (self.home / name / "data/mods").iterdir()], ["Alpha"])
        self.run_it("mods", "add", "123", "GammaID", "-i", "srv1")
        self.assertIn("Workshop item 123", self.run_it("mods", "list", "-i", "srv1"))
        self.assertFalse((self.game / "mods").exists())

    def test_wrong_kind_of_mod_command(self):
        self.server()
        self.assertIn("mods install", self.run_it("mods", "add", "./proj", "-i", "srv1", code=1))
        self.assertIn("mods add", self.run_it("mods", "install", "123", "-i", "srv1", code=1))
        self.assertIn("with -i", self.run_it("mods", "enable", "AlphaID", code=1))
        self.run_it("mods", "enable", "AlphaID", "-i", "main", code=1)
        self.run_it("mods", "install", "proj", "--publish", "-i", "srv1", code=1)
        self.run_it("mods", "install", "proj", "--force", code=1)
        self.write(self.source / "Old/mod.info", "id=Old\n")
        self.assertIn("Build 41 only", self.run_it("mods", "install", "Old"))
        self.assertIn("Build 41 only", self.run_it("mods", "install", "Old", "-i", "srv1", code=1))


if __name__ == "__main__":
    unittest.main()
