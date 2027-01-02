import tempfile
import unittest
from pathlib import Path
from studio.api import save, digest, jsonfile
from workflow.pose_kit import prepare, views, baseline
from workflow.project import load
from workflow.quality import policy, adapter_files
from adapters.pose_capture.render_adapter import manifest, verify


class PoseKit(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()
        self.kit = self.root / "input"
        self.kit.mkdir()
        self.cfg = self.root / "workflow.json"
        self.profile = self.root / "profile.json"
        self.dest = self.root / "offline"
        cfg = jsonfile(Path(__file__).resolve().parents[1] / "templates/serial.json")
        cfg["model"]["root"] = str(self.root)
        model = self.root / "seed.blend"
        model.write_bytes(b"BLENDER-v0000-fixture")
        self.base = cfg["model"]["seed"]
        self.base["model_sha256"] = digest(model)
        save(self.kit / "basis.json", self.base)
        save(self.kit / "rig.json", {"front": {"camera": {}, "posed": {}, "rake": {}}})
        ref = self.kit / "ref-front.png"
        ref.write_bytes(b"photo")
        (self.kit / "groups.npz").write_bytes(b"groups")
        (self.kit / "front-posed.npy").write_bytes(b"pose")
        (self.kit / "shoot.py").write_text("raise AssertionError()")
        save(
            self.kit / "registry.json",
            dict(pointer=self.base, files=manifest(self.kit)),
        )
        save(
            self.profile,
            dict(
                mesh="head",
                margin="film",
                attachments=[],
                curves=[],
                prefixes=[],
                follow=[],
                moving=[],
                tint="color",
                resource_count=1,
                width=720,
                side_light={},
                trace_x=[0, 1, 1],
                trace_y=[0, 1, 1],
                trace_z=1,
                groups=[0, 1, 2],
            ),
        )
        q = cfg["quality_v1"]
        q["adapter"] = dict(argv=["python3"], timeout_s=60)
        self.cond = q["conditions"][0]
        self.cond.update(
            adapter_input=dict(view="front", lamp="posed"),
            reference=str(ref),
            reference_sha256=digest(ref),
        )
        save(self.cfg, cfg)

    def install(self):
        return prepare(self.cfg, self.kit, self.profile, self.dest)

    def test_isolation(self):
        before = digest(self.cfg)
        p = load(self.install())
        adapter_files(policy(p))
        kit = self.dest / "kits" / self.base["commit"]
        verify(kit, self.base)
        self.assertFalse((kit / "shoot.py").exists())
        self.assertEqual(digest(self.cfg), before)
        self.assertEqual(Path(p.model["root"]), self.dest / "store")
        self.assertEqual(
            digest(self.dest / "store" / "seed.blend"), self.base["model_sha256"]
        )
        with self.assertRaises(FileExistsError):
            self.install()
        (kit / "profile.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "KIT_REGISTRY_HASH"):
            verify(kit, self.base)

    def test_bad_input(self):
        (self.kit / "front-posed.npy").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "KIT_REGISTRY_HASH"):
            self.install()
        self.assertFalse(self.dest.exists())

    def test_ref_mismatch(self):
        f = self.root / "other.png"
        f.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "KIT_VIEW_REFERENCE"):
            views(
                [
                    self.cond,
                    dict(self.cond, reference=str(f), reference_sha256=digest(f)),
                ]
            )

    def test_path_escape(self):
        with self.assertRaisesRegex(ValueError, "KIT_VIEW"):
            views([dict(self.cond, adapter_input=dict(view="../front", lamp="posed"))])
        with self.assertRaisesRegex(ValueError, "CAPTURE_JOB"):
            baseline(self.cfg, "../x")

    def test_symlinks(self):
        (self.kit / "alias").symlink_to(self.cfg)
        with self.assertRaisesRegex(ValueError, "KIT_SYMLINK"):
            self.install()

    def test_comparison(self):
        from PIL import Image
        from workflow.pose_compare import panel

        paths = [self.root / f"{i}.png" for i in range(3)]
        labels = ["reference", "basis", "candidate"]
        for p, c in zip(paths, ["red", "green", "blue"]):
            Image.new("RGB", (100, 40), c).save(p)
        out = self.root / "out.png"
        self.assertEqual(panel(paths, labels, out, (1, 1, 80, 20)), digest(out))
        with Image.open(out) as im:
            self.assertEqual(im.size, (240, 44))
            self.assertEqual(im.getpixel((180, 35)), (0, 0, 255))
        with self.assertRaises(FileExistsError):
            panel(paths, labels, out)
        with self.assertRaisesRegex(ValueError, "COMPARE_CROP"):
            panel(paths, labels, out, (99, 1, 2, 2))
        Image.new("RGB", (10, 10)).save(paths[-1])
        with self.assertRaisesRegex(ValueError, "COMPARE_SIZE"):
            panel(paths, labels, out)

    def test_replaced_registry_and_profile(self):
        q = policy(load(self.install()))
        kit = self.dest / "kits" / self.base["commit"]
        (kit / "profile.json").write_text("{}")
        save(kit / "registry.json", dict(pointer=self.base, files=manifest(kit)))
        with self.assertRaisesRegex(ValueError, "QUALITY_ADAPTER_FILE_CHANGED"):
            adapter_files(q)

    def test_baseline_rejects_live_store(self):
        config = self.install()
        (self.dest / "store" / "project_current.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "OFFLINE_ONLY"):
            baseline(config, "disabled")
