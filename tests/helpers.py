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
exec -a "$0" python3 -c 'import time; time.sleep(60)' "$@"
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
        shutil.copy(PZSERVER / "tests/fake_java.py", java)
        java.chmod(0o755)
        return folder

    def run_it(self, *args, code=0, answer="", prefix=True, **more):
        env = {**os.environ, "HOME": str(self.root), "PZDEV_HOME": str(self.home), "PZDEV_ZOMBOID": str(self.game),
               "XDG_CONFIG_HOME": "", "PYTHONPATH": f"{PROJECT}:{PZSERVER}", "PYTHONDONTWRITEBYTECODE": "1", **more}
        env.pop("PZDEV_SOURCE", None)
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
