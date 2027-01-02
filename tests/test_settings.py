from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from studio.api import jsonfile, save
from workflow.main import Workflow
from workflow.project import Project, load
from workflow.settings import configure, export


class Settings(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = jsonfile(Path(__file__).resolve().parents[1] / "templates/serial.json")
        self.cfg["model"]["root"] = str(self.root)
        self.config = self.root / "config.json"
        save(self.config, self.cfg)
        self.rules = dict(project=Project(self.cfg).identity, instructions="元指示",
                          actors={"a": "inspection", "b": "edit"}, scopes=["mat"],
                          operation_types=["material"], astra_only=["23"])
        self.policy = self.root / "workflow_policy.json"
        save(self.policy, self.rules)
        self.dest = self.root / "new"
        export(self.config, self.root, self.dest)
        self.path = self.dest / "launch-map.json"
        self.doc = self.dest / "project.json"
        self.args = SimpleNamespace(actor="a", stage=None, workspace=None, launch_model=None,
                                    config=self.path, resume=None, reserve_bytes=0)

    def test_roundtrip(self):
        self.assertEqual({p.name for p in self.dest.iterdir()}, {"launch-map.json", "project.json"})
        self.assertEqual(jsonfile(self.policy), self.rules)
        self.assertEqual(jsonfile(self.config), self.cfg)
        project = load(self.path)
        self.assertEqual(project.cfg, self.cfg)
        self.assertEqual(project.rules, self.rules)
        self.assertEqual(project.identity, self.rules["project"])
        configure(project, self.args)
        self.assertEqual((self.args.stage, self.args.workspace), ("issue", str(self.root)))
        with self.assertRaises(FileExistsError):
            export(self.config, self.root, self.dest)

    def test_binding(self):
        project = load(self.path)
        self.args.actor = "unknown"
        with self.assertRaisesRegex(ValueError, "LOCAL_ROLE"):
            configure(project, self.args)
        self.args.actor, self.args.stage = "a", "edit"
        with self.assertRaisesRegex(ValueError, "LOCAL_ROLE"):
            configure(project, self.args)
        self.args.stage = None
        save(self.path, dict(project.launch, llms={"a": "required"}))
        with self.assertRaisesRegex(ValueError, "MODEL_MISMATCH"):
            configure(load(self.path), self.args)
        self.args.launch_model = "required"
        configure(load(self.path), self.args)

    def test_changes(self):
        project = load(self.path)
        configure(project, self.args)
        client = Mock(project=project, model=SimpleNamespace(root=self.root))
        workflow = Workflow(client, self.args)
        doc = jsonfile(self.doc)
        doc["policy"]["instructions"] = "changed"
        save(self.doc, doc)
        with self.assertRaisesRegex(ValueError, "REGISTRATION_CHANGED"):
            workflow.check()
        client.authorize.assert_not_called()
        doc["config"]["project"] = "different"
        save(self.doc, doc)
        with self.assertRaisesRegex(ValueError, "PROJECT_MISMATCH"):
            load(self.path)

    def test_bad_legacy_policy(self):
        save(self.policy, dict(self.rules, project="other"))
        with self.assertRaisesRegex(ValueError, "PROJECT_POLICY"):
            export(self.config, self.root, self.root / "bad")
        self.assertFalse((self.root / "bad").exists())
