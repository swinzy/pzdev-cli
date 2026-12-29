"""The limit on running instances and the queue, with stand-ins for the game."""
import json
import os
import signal
import subprocess
import sys
import time
import unittest

from helpers import PROJECT, PZSERVER, CommandTest


class LimitsTest(CommandTest):
    def setUp(self):
        super().setUp()
        program = self.make_client_program()
        for name in ("a", "b", "c"):
            self.run_it("create", "client", name, f"program={program}", "steam=off")
            self.addCleanup(self.run_it, "stop", name, "--force")

    def background(self, *args):
        env = {**os.environ, "HOME": str(self.root), "PZDEV_HOME": str(self.home), "PYTHONDONTWRITEBYTECODE": "1",
               "XDG_CONFIG_HOME": "", "XDG_STATE_HOME": "", "PYTHONPATH": f"{PROJECT}:{PZSERVER}",
               "FAKE_BRIDGE": str(PROJECT / "tests/fake_bridge.py")}
        process = subprocess.Popen([sys.executable, "-m", "pzdev", *args], env=env, cwd=self.root,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def wait_for(self, text):
        for _ in range(50):
            if text in (output := self.run_it("limits")):
                return output
            time.sleep(0.1)
        self.fail(output)

    def test_setting(self):
        self.assertIn("servers: 0 running, no limit", self.run_it("limits"))
        self.assertIn("clients: 0 running, at most 4", self.run_it("limits", "servers=5", "clients=4"))
        self.assertIn("servers: 0 running, no limit", self.run_it("limits", "servers=off"))
        self.assertEqual(json.loads((self.root / ".config/pz-dev/limits.json").read_text()),
                         {"servers": None, "clients": 4})
        for wrong in ("clients=0", "clients=x", "others=1", "clients"):
            self.run_it("limits", wrong, code=1)

    def test_times_from_other_time_zones(self):
        self.run_it("start", "a", TZ="UTC")
        now = time.time()
        shown = [time.strftime("%Y-%m-%d %H:%M", time.gmtime(now + 5 * 3600 - ago)) for ago in (0, 60)]
        self.assertRegex(self.run_it("limits", TZ="XYZ-5"), f"a since ({'|'.join(shown)})")
        self.write(self.home / "b/kept.json", '{"by": null, "since": "2026-12-29 06:20"}')
        self.assertIn("kept since 2026-12-29 06:20", self.run_it("list"))

    def test_queue(self):
        self.run_it("limits", "clients=1")
        self.run_it("start", "a")
        self.assertIn("client a since", self.run_it("start", "b", "--wait", "0", code=1))
        gone = self.background("start", "b")
        self.wait_for("1. b since")
        later = self.background("start", "c")
        self.wait_for("2. c since")
        gone.send_signal(signal.SIGKILL)  # gives up its place
        self.assertIn("1. c since", self.wait_for("1. c since"))
        self.run_it("kill", "a")
        self.assertEqual(later.wait(20), 0)
        self.assertIn("number 2 in the queue", later.stdout.read())
        output = self.run_it("limits")
        self.assertIn("clients: 1 running, at most 1\n  c since", output)
        self.assertNotIn("waiting", output)

    def test_everybody_waits_for_the_first(self):
        program = self.make_server_program()
        for name in ("s", "t"):
            self.run_it("create", "server", name, f"program={program}", "steam=off")
            self.addCleanup(self.run_it, "stop", name, "--force")
        env = {"FAKE_JAVA": str(PZSERVER / "tests/fake_java.py")}
        self.run_it("limits", "servers=1", "clients=1")
        self.run_it("start", "s", **env)
        self.background("start", "t")
        self.wait_for("1. t since")
        self.assertIn("number 2", self.run_it("start", "a", "--wait", "0", code=1))
        self.run_it("start", "a", "--join", "s", "--wait", "0")  # a running server gets its client

    def test_slot_ends_with_the_process(self):
        self.run_it("limits", "clients=1")
        self.run_it("start", "a")
        self.assertIn("a since", self.run_it("limits"))
        pid = int(self.run_it("list").split("running (")[1].split(")")[0])
        os.kill(pid, signal.SIGKILL)
        self.wait_for("clients: 0 running")
        self.assertIn("did not start", self.run_it("start", "b", code=1, FAKE_MODE="crash"))
        self.assertIn("clients: 0 running", self.run_it("limits"))


if __name__ == "__main__":
    unittest.main()
