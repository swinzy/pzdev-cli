"""Runs pz-dev in temporary folders, with stand-ins for the game."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
PZSERVER = next(folder for folder in (PROJECT / "pzserver-cli", PROJECT.parent / "pzserver-cli") if folder.is_dir())
CLIENT = """#!/bin/bash
echo "args $*"
[ "$FAKE_MODE" = crash ] && exit 1
for arg; do [[ $arg = -cachedir=* ]] && echo "client log" > "${arg#*=}/console.txt"; done
exec -a "$0" python3 "$FAKE_BRIDGE" "$@"
"""
SERVER = """#!/usr/bin/env python3
import os, runpy, sys, threading
sys.path.insert(0, os.path.dirname(os.environ["FAKE_BRIDGE"]))
import fake_bridge
threading.Thread(target=fake_bridge.main, args=("server",), daemon=True).start()
sys.argv[0] = os.environ["FAKE_JAVA"]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.source, self.game, self.home = self.root / "my share", self.root / "Zomboid", self.root / "home"

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def make_client_program(self):
        folder = self.root / "client" / "projectzomboid"
        self.write(folder / "ProjectZomboid64", CLIENT)
        (folder / "ProjectZomboid64").chmod(0o755)
        self.write(folder / "projectzomboid.jar", "")
        self.write(folder / "start-server.sh", "")
        self.write(folder / "ProjectZomboid64.json", "{}")
        return folder.parent

    def make_server_program(self):
        folder = self.root / "server"
        self.write(folder / "ProjectZomboid64", "")
        self.write(folder / "java/projectzomboid.jar", "")
        self.write(folder / "start-server.sh", "")
        self.write(folder / "ProjectZomboid64.json", json.dumps({
            "mainClass": "zombie/network/GameServer", "classpath": ["java/."], "vmArgs": ["-Xmx8g"]}))
        java = folder / "jre64/bin/java"
        java.parent.mkdir(parents=True)
        java.write_text(SERVER)
        java.chmod(0o755)
        return folder

    def run_it(self, *args, code=0, answer="", prefix=True, **more):
        env = {**os.environ, "HOME": str(self.root), "PZDEV_HOME": str(self.home), "PZDEV_ZOMBOID": str(self.game),
               "FAKE_BRIDGE": str(PROJECT / "tests/fake_bridge.py"), "FAKE_JAVA": str(PZSERVER / "tests/fake_java.py"),
               "XDG_CONFIG_HOME": "", "XDG_STATE_HOME": "", "PYTHONPATH": f"{PROJECT}:{PZSERVER}", "PYTHONDONTWRITEBYTECODE": "1", **more}
        for name in ("PZDEV_SOURCE", "PZDEV_CLIENT", "PZDEV_SERVER", "PZDEV_CLICK", "PZDEV_KEYS", "PZDEV_PICTURE", "PZDEV_PORT",
                     "PZDEV_RENDER_NODE"):
            if name not in more:
                env.pop(name, None)
        if prefix:
            env["PZDEV_SOURCE"] = str(self.source)
        data = answer if isinstance(answer, bytes) else answer.encode()
        result = subprocess.run([sys.executable, "-m", "pzdev", *map(str, args)], env=env, cwd=self.root, input=data,
                                capture_output=True)
        self.output = result.stdout
        text = result.stdout.decode(errors="replace") + result.stderr.decode()
        self.assertEqual(result.returncode, code, text)
        self.assertNotIn("Traceback", text)
        self.assertEqual([path for path in self.root.rglob(".pz*") if path.name.startswith((".pz-dev-", ".pz-server-"))],
                         [])
        return text
