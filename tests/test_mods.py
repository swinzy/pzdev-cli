"""Mods of the real client, in temporary folders."""
import struct
import unittest

from helpers import CommandTest



class ModsTest(CommandTest):
    def setUp(self):
        super().setUp()
        self.mod = self.source / "proj" / "Contents" / "mods" / "Alpha"
        self.write(self.mod / "42" / "mod.info", "name=A\nid=AlphaID\n")
        self.write(self.mod / "42" / "a.lua", "one")
        (self.mod / "common").mkdir()
        self.preview = self.source / "proj" / "preview.png"
        self.preview.write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", 512, 512))
        self.text = self.source / "proj" / "workshop.txt"
        self.staged = self.game / "Workshop" / "Alpha"

    def test_paths(self):
        installed = self.game / "mods" / "Alpha" / "42" / "a.lua"
        for path, prefix in (("proj", True), ("proj/Contents/mods/Alpha", True), ("proj/Contents/mods", True),
                             (str(self.source / "proj"), True), ("./my share/proj", True), ("my share/proj", False)):
            self.run_it("mods", "install", path, prefix=prefix)
            self.assertTrue(installed.is_file(), path)
            self.run_it("mods", "remove", "-y", "Alpha")
            self.assertFalse(installed.exists())
        self.assertIn("No such folder", self.run_it("mods", "install", "missing", code=1))

    def test_update_removes_old_files_and_keeps_other_mods(self):
        self.write(self.game / "mods" / "Other" / "42" / "mod.info", "id=Other")
        self.run_it("mods", "install", "proj")
        (self.mod / "42" / "a.lua").rename(self.mod / "42" / "b.lua")
        self.run_it("mods", "install", "proj")
        self.assertEqual(sorted(p.name for p in (self.game / "mods" / "Alpha" / "42").iterdir()), ["b.lua", "mod.info"])
        self.assertTrue((self.game / "mods" / "Alpha" / "common").is_dir())
        self.assertTrue((self.game / "mods" / "Other").is_dir())

    def test_failed_copy_keeps_the_old_one(self):
        self.run_it("mods", "install", "proj")
        (self.mod / "42" / "broken").symlink_to("nowhere")
        self.run_it("mods", "install", "proj", code=1)
        self.assertTrue((self.game / "mods" / "Alpha" / "42" / "a.lua").is_file())

    def test_publish_and_warning(self):
        self.run_it("mods", "install", "--publish", "proj")
        self.assertTrue((self.staged / "Contents" / "mods" / "Alpha" / "42" / "a.lua").is_file())
        self.assertTrue((self.staged / "preview.png").is_file())
        self.assertIn("no effect", self.run_it("mods", "install", "proj"))
        self.staged.rename(self.game / "Workshop" / "Renamed")
        self.run_it("mods", "install", "--publish", "proj")
        self.assertFalse(self.staged.exists())

    def test_workshop_text(self):
        self.text.write_text("id=5\ntitle=A\n")
        self.run_it("mods", "install", "--publish", "proj")
        staged = self.staged / "workshop.txt"
        self.assertEqual(staged.read_text(), self.text.read_text())
        self.text.write_text("id=5\ntitle=B\n")
        self.assertIn("kept", self.run_it("mods", "install", "--publish", "proj"))
        self.assertIn("title=A", staged.read_text())
        self.run_it("mods", "install", "--publish", "--text", "proj")
        self.assertIn("title=B", staged.read_text())

    def test_other_workshop_id_changes_nothing(self):
        self.text.write_text("id=5\ntitle=A\n")
        self.run_it("mods", "install", "--publish", "proj")
        lua = self.staged / "Contents" / "mods" / "Alpha" / "42" / "a.lua"
        old_preview = self.preview.read_bytes()
        self.write(self.mod / "42" / "a.lua", "two")
        self.preview.write_bytes(old_preview + b"new")
        for text, options in (("title=C\n", ["--text"]), ("id=6\n", ["--text"]), ("id=6\n", [])):
            self.text.write_text(text)
            self.assertIn("Nothing was installed", self.run_it("mods", "install", "--publish", *options, "proj", code=1))
            self.assertEqual(lua.read_text(), "one")
            self.assertEqual((self.staged / "preview.png").read_bytes(), old_preview)
            self.assertEqual((self.staged / "workshop.txt").read_text(), "id=5\ntitle=A\n")
        self.text.write_text("title=C\n")
        self.assertIn("kept", self.run_it("mods", "install", "--publish", "proj"))
        self.assertEqual(lua.read_text(), "two")
        self.assertIn("id=5", (self.staged / "workshop.txt").read_text())

    def test_publish_refuses_what_the_game_refuses(self):
        self.write(self.mod / "42" / "x.sh", "")
        self.write(self.source / "proj" / "Contents" / "note.txt", "")
        self.preview.write_bytes(b"no image")
        output = self.run_it("mods", "install", "--publish", "proj", code=1)
        for text in ("x.sh", "note.txt", "not a PNG"):
            self.assertIn(text, output)
        self.assertFalse(self.staged.exists())

    def get(self, field, *options):
        self.run_it("mods", "get", "proj", field, *options)
        return self.output

    def png(self, width, height):
        return b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", width, height) + b"\r\n\xff"

    def test_get_and_set_text(self):
        info = self.mod / "42" / "mod.info"
        info.write_bytes(b"name=A\r\nid=AlphaID\r\npack=x\r\nrequire=\\B\r\n")
        self.run_it("mods", "set", "proj", "workshop.title", "T\u2122")
        self.run_it("mods", "set", "proj", "workshop.description", answer="one\n\n[b]two=2[/b]\n")
        self.run_it("mods", "set", "proj", "workshop.tags", "Build 42; Items;Items")
        self.assertIn("not one of", self.run_it("mods", "set", "proj", "workshop.tags", "Build 42;Nonsense"))
        self.assertEqual(self.text.read_text(), "version=1\ntitle=T\u2122\ndescription=one\ndescription=\n"
                                                "description=[b]two=2[/b]\ntags=Build 42;Nonsense\n")
        self.assertEqual(self.get("workshop.description"), b"one\n\n[b]two=2[/b]\n")
        self.run_it("mods", "set", "proj", "workshop.description", "short")
        self.assertEqual(self.text.read_text().count("description="), 1)
        self.run_it("mods", "set", "proj", "mod.modversion", "1.2")
        self.run_it("mods", "set", "proj", "mod.require", "")
        self.assertEqual(info.read_bytes(), b"name=A\r\nid=AlphaID\r\npack=x\r\nmodversion=1.2\r\n")
        before = info.read_bytes(), self.text.read_bytes()
        for field, value in (("workshop.visibility", "all"), ("workshop.id", "x"), ("workshop.title", "a\nb"),
                             ("mod.id", ""), ("mod.versionMin", "new"), ("mod.description", "my name=x"),
                             ("mod.icon", "file.png")):
            self.run_it("mods", "set", "proj", field, value, code=1)
        self.assertEqual((info.read_bytes(), self.text.read_bytes()), before)
        self.run_it("mods", "get", "proj", "nonsense", code=2)

    def test_get_and_set_images(self):
        poster = self.png(300, 200)
        self.run_it("mods", "get", "proj", "mod.poster", code=1)
        self.run_it("mods", "set", "proj", "mod.poster", answer=poster)
        self.assertEqual((self.mod / "42" / "poster.png").read_bytes(), poster)
        self.assertEqual(self.get("mod.poster"), poster)
        self.run_it("mods", "set", "proj", "workshop.preview", answer=poster, code=1)
        self.run_it("mods", "set", "proj", "workshop.preview", answer=self.png(256, 256))
        self.assertEqual(self.get("workshop.preview"), self.png(256, 256))
        self.run_it("mods", "set", "proj", "mod.icon", answer=b"text", code=1)
        self.write(self.mod / "42" / "mod.info", "id=AlphaID\nicon=../../../../../secret.png\n")
        secret = self.source / "secret.png"
        secret.write_bytes(poster)
        self.assertIn("outside", self.run_it("mods", "get", "proj", "mod.icon", code=1))
        self.assertIn("outside", self.run_it("mods", "set", "proj", "mod.icon", answer=self.png(1, 1), code=1))
        self.assertEqual(secret.read_bytes(), poster)

    def test_target_and_several_mods(self):
        self.run_it("mods", "install", "proj")
        self.assertIn("mod.name: A", self.run_it("mods", "info", "AlphaID"))
        self.run_it("mods", "install", "--publish", "proj")
        self.assertIn("more than once", self.run_it("mods", "info", "AlphaID", code=1))
        self.write(self.mod.parent / "Beta" / "common" / "mod.info", "id=BetaID\nname=B\n")
        self.write(self.mod.parent / "Beta" / "42.5" / "mod.info", "id=BetaID\nname=B5\n")
        self.write(self.mod.parent / "Beta" / "42.13" / "mod.info", "id=BetaID\nname=B13\n")
        self.assertIn("--mod", self.run_it("mods", "get", "proj", "mod.name", code=1))
        self.assertEqual(self.get("mod.name", "--mod", "BetaID"), b"B13\n")
        self.assertIn("mod added: BetaID", self.run_it("mods", "info", "proj"))
        self.run_it("mods", "get", "proj/Contents/mods/Alpha", "workshop.title", code=1)

    def test_publish_shows_changes_and_empty_fields(self):
        output = self.run_it("mods", "install", "--publish", "proj")
        self.assertNotIn("Changed since", output)
        for field in ("workshop.title", "workshop.tags", "workshop.id", "mod.author", "mod.icon"):
            self.assertIn(f"Warning: {field} is empty", output)
        self.assertNotIn("mod.name is empty", output)
        self.text.write_text("id=5\ntitle=A\ntags=Items\n")
        output = self.run_it("mods", "install", "--publish", "proj")
        self.assertNotIn("workshop.title is empty", output)
        self.run_it("mods", "set", "proj", "mod.name", "New")
        self.run_it("mods", "set", "proj", "workshop.tags", "Food")
        output = self.run_it("mods", "install", "--publish", "proj")
        self.assertIn("mod.name: A -> New", output)
        self.assertIn("Not applied (installed -> project):\n  workshop.tags: Items -> Food", output)
        output = self.run_it("mods", "install", "--publish", "--text", "proj")
        self.assertIn("Changed in workshop.txt:\n  workshop.tags: Items -> Food", output)
        output = self.run_it("mods", "install", "--publish", "proj")
        self.assertNotIn("Changed since", output)
        self.assertNotIn("Not applied", output)

    def test_publish_needs_a_preview(self):
        old = self.preview.read_bytes()
        self.preview.unlink()
        self.assertIn("preview.png is missing", self.run_it("mods", "install", "--publish", "proj", code=1))
        self.assertFalse(self.staged.exists())
        self.preview.write_bytes(old)
        self.run_it("mods", "install", "--publish", "proj")
        self.preview.write_bytes(self.png(512, 512))
        self.assertIn("workshop.preview: image differs", self.run_it("mods", "install", "--publish", "proj"))
        self.preview.unlink()
        self.run_it("mods", "install", "--publish", "proj", code=1)
        self.assertEqual((self.staged / "preview.png").read_bytes(), self.png(512, 512))

    def test_force(self):
        self.write(self.mod / "42" / "x.sh", "")
        old = self.preview.read_bytes()
        self.preview.unlink()
        self.assertIn("--force", self.run_it("mods", "install", "--publish", "proj", code=1))
        output = self.run_it("mods", "install", "--publish", "--force", "proj")
        self.assertIn("Warning: the game would refuse", output)
        self.assertIn("preview.png is missing", output)
        self.assertTrue((self.staged / "Contents" / "mods" / "Alpha" / "42" / "x.sh").is_file())
        self.assertFalse((self.staged / "preview.png").exists())
        (self.mod / "42" / "x.sh").unlink()
        self.preview.write_bytes(old)
        self.text.write_text("id=5\n")
        self.run_it("mods", "install", "--publish", "proj")
        self.preview.unlink()
        self.text.write_text("id=6\n")
        output = self.run_it("mods", "install", "--publish", "--force", "proj")
        self.assertIn("Workshop ID 5", output)
        self.assertIn("kept the installed", output)
        self.assertEqual((self.staged / "preview.png").read_bytes(), old)
        self.assertEqual((self.staged / "workshop.txt").read_text(), "id=5\n")
        self.assertIn("Workshop ID 5", self.run_it("mods", "install", "--publish", "--force", "--text", "proj"))
        self.assertEqual((self.staged / "workshop.txt").read_text(), "id=6\n")
        self.run_it("mods", "install", "--publish", "--force", "missing", code=1)

    def test_remove(self):
        self.text.write_text("id=5\n")
        self.run_it("mods", "install", "proj")
        self.run_it("mods", "install", "--publish", "proj")
        self.assertIn("Workshop ID 5", self.run_it("mods", "remove", "--publish", "AlphaID", code=1, answer="n\n"))
        self.assertTrue(self.staged.is_dir())
        self.run_it("mods", "remove", "--test", "AlphaID", answer="y\n")
        self.assertFalse((self.game / "mods" / "Alpha").exists())
        self.assertTrue(self.staged.is_dir())
        self.assertIn("AlphaID (Workshop ID 5)", self.run_it("mods", "list"))
        self.run_it("mods", "remove", "--publish", "-y", "AlphaID")
        self.assertFalse(self.staged.exists())
        for name in ("AlphaID", "..", "", "/"):
            self.run_it("mods", "remove", "-y", name, code=1)

    def test_remove_link_keeps_its_target(self):
        (self.game / "mods").mkdir(parents=True)
        (self.game / "mods" / "Alpha").symlink_to(self.mod)
        self.run_it("mods", "remove", "-y", "Alpha")
        self.assertTrue((self.mod / "42" / "a.lua").is_file())


if __name__ == "__main__":
    unittest.main()
