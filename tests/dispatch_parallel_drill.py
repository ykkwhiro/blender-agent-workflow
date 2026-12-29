"""Actual CLI subprocesses, fake GitHub, and Blender files; no live API access."""
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import dispatch_drill as d
from studio.api import digest
from studio.project import load


def exercise():
    # Read-only investigator runs without access to any blend file.
    def research(action, x=None, fail=None):
        return d.run(action, x, fail, research_only=True, config_path=research_cfg)

    def start(a, name, research_mode=False):
        who = {"job": a["job_id"], "thread": name}
        runner = research if research_mode else d.run
        b = runner("start", who)
        assert b["run"]
        if a["job"]["role"] == "worker":
            who["grant"] = b["grant"]
        return who

    def finish_research(a, who):
        return research("finish", who | {"comparison": a["job"]["comparison"],
                        "verdict": "different", "reason": "dry", "reference": "VIEW_A",
                        "method": "isolated trial", "scope": ["panel_right"]})

    def submit(a, who):
        c = {"commit": "c" * 40, "branch": a["job"]["branch"], "model_sha256": digest(d.saved)}
        assert d.run("finish", who | {"base": a["job"]["base"], "changed": ["panel_right"],
                     "result": "dry", "evidence": "fixture", "candidate": c})["state"] == "review_wait"
        return c

    def review(issue, candidate, verdict):
        a = d.run("tick")
        assert a["issue"] == issue and a["job"]["role"] == "review", a
        who = start(a, "reviewer")
        x = who | {"base": a["job"]["base"], "candidate": candidate,
                   "verdict": verdict, "result": "fixture"}
        r = d.run("finish", x)
        d.run("finish", x, "STALE_JOB")
        return r

    a17 = research("tick")
    assert a17["issue"] == "17" and a17["job"]["role"] == "research"
    r17 = start(a17, "r1", True)
    # Exactly one remaining research slot: compete in independent OS processes.
    a8 = d.race("tick", {})
    assert a8["issue"] == "8"
    r8 = start(a8, "r2", True)
    assert not research("tick")["launch"]
    assert finish_research(a17, r17)["state"] == "ready"
    w17 = d.run("tick")
    assert w17["issue"] == "17" and w17["job"]["role"] == "worker"
    research("start", {"job": w17["job_id"], "thread": "bad"}, "RESEARCH_ONLY")
    p17 = start(w17, "editor")
    a4 = research("tick")
    assert a4["issue"] == "4"
    r4 = start(a4, "r1", True)
    assert len(d.run("queue", live=False)["active_jobs"]) == 3
    assert not research("tick")["launch"]
    assert finish_research(a8, r8)["state"] == "ready"
    c17 = submit(w17, p17)
    assert review("17", c17, "revise")["state"] == "held"
    assert d.run("queue", live=False)["basis"]["commit"] == d.SEED["commit"]
    w8 = d.run("tick")
    assert w8["issue"] == "8" and w8["job"]["role"] == "worker"
    p8 = start(w8, "editor")
    assert finish_research(a4, r4)["state"] == "ready"
    a3 = research("tick")
    assert a3["issue"] == "3"
    r3 = start(a3, "r2", True)
    c8 = submit(w8, p8)
    assert review("8", c8, "revise")["state"] == "held"
    w4 = d.run("tick")
    assert w4["issue"] == "4" and w4["job"]["role"] == "worker"
    p4 = start(w4, "editor")
    c4 = submit(w4, p4)
    assert review("4", c4, "pass")["basis"] == c4
    assert finish_research(a3, r3)["state"] == "discovered"
    refresh = research("tick")
    assert refresh["issue"] == "3" and refresh["job"]["base"] == c4["commit"]
    assert refresh["job"]["prior_plan"]["method"] == "isolated trial"
    r3 = start(refresh, "r2", True)
    assert finish_research(refresh, r3)["state"] == "ready"
    w3 = d.run("tick")
    assert w3["job"]["base"] == c4["commit"]
    p3 = start(w3, "editor")
    assert d.run("check", p3, live=False)["valid"]
    assert d.run("fail", p3 | {"reason": "end dry"})["released"]
    q = d.run("queue", live=False)
    assert not q["active_jobs"]
    assert d.run("rollback", {"seq": q["seq"]})["rolled_back"]
    q = d.run("queue", live=False)
    assert q["status"] == "migration_required"
    assert d.run("migrate", {"seq": q["seq"]})["migrated"]
    q = d.run("queue", live=False)
    assert q["basis"] == c4 and not q["active_jobs"]
    assert q["records"]["17"]["state"] == q["records"]["8"]["state"] == "held"
    assert q["records"]["4"]["state"] == "reviewed"
    print("PASS synthetic parallel pipeline, revisions, promotion, refresh, real file hashes, concurrent claim and migration/rollback", flush=True)


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        d.tmp = Path(folder)
        d.seed = d.tmp / "seed.blend"
        d.saved = d.tmp / "dispatch-models" / ("c" * 40 + ".blend")
        for f in (d.seed, d.saved):
            f.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["blender", "-b", "--factory-startup", "-t", "1", "--python-exit-code", "1",
                        "--python-expr", f"import bpy; bpy.ops.wm.save_as_mainfile(filepath={str(d.seed)!r});"
                        f"bpy.context.scene.frame_set(2); bpy.ops.wm.save_as_mainfile(filepath={str(d.saved)!r})"],
                       check=True, capture_output=True, timeout=60)
        cfg = load().cfg
        cfg["model"]["root"] = str(d.tmp)
        cfg["model"]["seed"]["model_sha256"] = digest(d.seed)
        d.config = d.tmp / "config.json"
        d.config.write_text(json.dumps(cfg))
        # Same project identity with intentionally inaccessible private directory.
        cfg["model"]["root"] = "/no-blender-files-on-investigator"
        research_cfg = d.tmp / "research.json"
        research_cfg.write_text(json.dumps(cfg))
        d.snapshot = d.tmp / "issues"
        d.snapshot.write_text(json.dumps({str(n): d.fixture(n) for n in (17, 8, 4, 3, 2)}))
        fake = d.tmp / "gh"
        fake.write_text("#!" + sys.executable + "\n" + (d.ROOT / "tests/dispatch_gh.py").read_text())
        fake.chmod(0o700)
        d.env = dict(os.environ, PATH=folder, GH_CONFIG_DIR=folder)
        exercise()
