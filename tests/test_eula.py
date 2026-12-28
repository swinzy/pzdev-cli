"""The statement about the terms of service."""
import json
import os
import pty
import subprocess
import sys
import unittest
from datetime import datetime

from helpers import PROJECT, PZSERVER, CommandTest


class EulaTest(CommandTest):
    def setUp(self):
        super().setUp()
        self.path = self.root / ".config/pz-dev/eula.json"
        self.program = self.make_client_program()
        self.set_terms(1)
        (self.root / ".local/share/Steam/steamapps/common").mkdir(parents=True)
        (self.root / ".local/share/Steam/steamapps/common/ProjectZomboid").symlink_to(self.program)

    def set_terms(self, version):
        self.write(self.program / "projectzomboid/media/lua/client/ISUI/ISTermsOfServiceUI.lua",
                   f"--****\nlocal TERMS_OF_SERVICE_VERSION = {version}\n")

    def is_agreed(self):
        code = "import sys; from pzdev.eula import is_agreed; print(is_agreed(sys.argv[1]))"
        env = {**os.environ, "HOME": str(self.root), "XDG_CONFIG_HOME": "", "PYTHONPATH": f"{PROJECT}:{PZSERVER}",
               "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run([sys.executable, "-c", code, self.program / "projectzomboid"], env=env, check=True,
                              capture_output=True, text=True).stdout == "True\n"

    def in_terminal(self, *args, answer="", code=0):
        env = {**os.environ, "HOME": str(self.root), "XDG_CONFIG_HOME": "", "PYTHONPATH": f"{PROJECT}:{PZSERVER}",
               "PZDEV_HOME": str(self.home), "PYTHONDONTWRITEBYTECODE": "1"}
        ours, theirs = pty.openpty()
        os.write(ours, answer.encode())
        process = subprocess.Popen([sys.executable, "-m", "pzdev", "eula", *args], env=env, cwd=self.root,
                                   stdin=theirs, stdout=theirs, stderr=theirs)
        os.close(theirs)
        text = b""
        try:
            while part := os.read(ours, 4096):
                text += part
        except OSError:  # Linux reports the end of a terminal like this
            pass
        os.close(ours)
        self.assertEqual(process.wait(), code, text)
        return text.decode()

    def saved(self):
        return json.loads(self.path.read_text())

    def test_agreeing_needs_a_person(self):
        for args in (["eula"], ["eula", "agree"]):
            self.assertIn("Only you can agree", self.run_it(*args, answer="y\n", code=1))
        self.assertFalse(self.path.exists())

    def test_question(self):
        self.assertIn("(y/n)", self.in_terminal(answer="y\n"))
        saved = self.saved()
        self.assertIs(saved["agreed"], True)
        self.assertIn("I agree", saved["statement"])
        date = datetime.fromisoformat(saved["date"])
        self.assertLess(abs((datetime.now().astimezone() - date).total_seconds()), 60)
        text = self.in_terminal(answer="what\n", code=1)
        self.assertIn(saved["date"], text)
        self.assertEqual(self.saved(), saved)
        self.in_terminal(answer="n\n")
        self.assertIs(self.saved()["agreed"], False)

    def test_answer_as_argument(self):
        self.in_terminal("agree")
        self.assertIs(self.saved()["agreed"], True)
        self.run_it("eula", "disagree")
        self.assertIs(self.saved()["agreed"], False)
        self.assertIn("do not agree", self.saved()["statement"])

    def test_new_terms_need_a_new_answer(self):
        self.assertFalse(self.is_agreed())
        self.in_terminal("agree")
        self.assertEqual(self.saved()["terms_version"], 1)
        self.assertTrue(self.is_agreed())
        self.set_terms(2)
        self.assertFalse(self.is_agreed())
        self.assertIn("does not count", self.in_terminal(answer="y\n"))
        self.assertTrue(self.is_agreed())
        self.run_it("eula", "disagree")
        self.assertFalse(self.is_agreed())

    def test_answer_without_a_version(self):
        self.in_terminal("agree")
        saved = self.saved()
        del saved["terms_version"]
        self.write(self.path, json.dumps(saved))
        self.assertFalse(self.is_agreed())
        self.assertIn("does not count", self.in_terminal(answer="y\n"))
        self.assertTrue(self.is_agreed())

    def test_finds_the_client(self):
        (self.root / ".local/share/Steam/steamapps/common/ProjectZomboid").unlink()
        self.assertIn("--program", self.in_terminal("agree", code=1))
        self.assertFalse(self.path.exists())
        self.in_terminal("agree", "--program", str(self.program))
        self.path.unlink()
        self.run_it("create", "client", "test1", f"program={self.program}")
        self.in_terminal("agree")
        self.assertTrue(self.is_agreed())

    def test_broken_file(self):
        self.write(self.path, "{}")
        self.assertIn("Answer again", self.in_terminal(code=1))
        self.in_terminal("agree")
        self.assertIs(self.saved()["agreed"], True)


if __name__ == "__main__":
    unittest.main()
