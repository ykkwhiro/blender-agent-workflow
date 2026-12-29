"""Real Blender and dispatcher, fake remote. Run python tests/text_protection_test.py."""
import subprocess
import unittest
import dispatch_exclusive
from studio.api import data, digest, jsonfile


class ProtectedText(dispatch_exclusive.Hybrid):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The module sentinel must never run, even on candidate reload.
        cls.marker = cls.basefile.with_suffix(".ran")
        cls.edit(cls.basefile, cls.basefile, """
a = bpy.data.texts.new("module.py")
a.use_module = True
a.write("open(" + repr(marker) + ", 'w').close()\\n")
b = bpy.data.texts.new("notes")
b.write("Ω  \\n\\n")
""")

    @classmethod
    def edit(cls, source, target, script):
        expr = f"""import bpy
marker = {str(cls.marker)!r}
{script}
bpy.ops.wm.save_as_mainfile(filepath={str(target)!r}, relative_remap=False)
"""
        subprocess.run(["blender", "-b", "--disable-autoexec", "-t", "1", str(source),
                        "--python-exit-code", "2", "--python-expr", expr],
                       check=True, capture_output=True, timeout=90)
        assert not cls.marker.exists()

    def test_native_signature(self):
        # Direct Blender model audit, including unsupported external Text.
        code = r"""
import bpy, sys
sys.path.insert(0, sys.argv[-1])
from adapters import blender_blocks as blocks
bpy.ops.wm.read_factory_settings(use_empty=True)
t = bpy.data.texts.new("notes")
t.write("Ω  \n\n")
original = blocks.model_signature()
for content in ("Ω  \n", "Ω\n\n", "ω  \n\n", "Ω  \n\n "):
    t.from_string(content)
    assert blocks.model_signature() != original
t.from_string("Ω  \n\n")
assert blocks.model_signature() == original
t.filepath = "/unused.txt"
try:
    blocks.text_signature()
except ValueError as exc:
    assert str(exc) == "BLOCK_UNSUPPORTED_TEXT"
else:
    raise AssertionError("External Text accepted")
"""
        subprocess.run(["blender", "-b", "--disable-autoexec", "-t", "1",
                        "--python-exit-code", "2", "--python-expr", code, "--",
                        str(dispatch_exclusive.fixture.ROOT)], check=True, timeout=90)

    def test_changes(self):
        first, second = self.cmd("tick"), self.cmd("tick")
        self.whole(first)
        self.research(second, "left", "b")
        claim = self.cmd("tick")
        worker = self.start_worker(claim, "editor")
        request = dict(worker, result="test", evidence="fixture", base=self.base["commit"],
                       changed=["whole_blend"])
        folder = self.root / "integration-models"
        folder.mkdir(exist_ok=True)
        for i, change in enumerate([
            'b.write("x")', 'b.from_string("Ω  \\n")', 'b.name="new"',
            'b.use_module=True', 'b.use_fake_user=False', 'b.indentation="TABS"',
            'bpy.data.texts.remove(b)', 'bpy.data.texts.new("extra")',
            'bpy.data.texts["module.py"].use_module=False',
        ]):
            with self.subTest(change=change):
                commit = f"{i+1:040x}"
                target = folder / (commit + ".blend")
                self.edit(self.basefile, target, 'b=bpy.data.texts["notes"]\n' + change)
                cand = dict(commit=commit, branch=claim["job"]["branch"], model_sha256=digest(target))
                db = jsonfile(self.root / "db")
                db["commits"][commit] = dict(tree="b"*40, parents=[self.base["commit"]])
                db["refs"]["refs/heads/" + cand["branch"]] = commit
                (self.root / "db").write_bytes(data(db))
                self.cmd("finish", dict(request, candidate=cand), fail="BLOCK_TEXT_CHANGED")
                self.assertTrue(self.cmd("check", worker)["valid"])
                self.assertFalse(self.marker.exists())

    def test_exclusive(self):
        super().test_exclusive()
        self.assertFalse(self.marker.exists())


if __name__ == "__main__":
    unittest.main(defaultTest=["ProtectedText.test_native_signature", "ProtectedText.test_exclusive",
                               "ProtectedText.test_changes"], verbosity=2)
