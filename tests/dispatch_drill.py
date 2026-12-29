"""Run real CLI in child processes. No network calls; generated fixtures only."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio.api import digest
from studio.basis import SEED
from studio.issue_store import OWNER
from studio.project import load


def fixture(n):
    return {
        "number": n,
        "title": f"[高] VIEW_A sample {n}",
        "state": "open",
        "user": {"login": OWNER},
        "assignees": [],
        "labels": [],
        "body": f"状態：問題発見\n問題：symptom {n}\n参照：VIEW_A\n方針：isolate factors #202 #101",
        "comments": 0,
        "notes": [],
    }


def run(action, x=None, fail=None, live=True, research_only=False, config_path=None):
    # Only this test process changes the private file root. No production override.
    args = [sys.executable, "-m", "studio.dispatch", action, "--config", str(config_path or config)]
    if live:
        args.append("--live")
    if research_only:
        args.append("--research-only")
    p = subprocess.run(
        args,
        check=False,
        cwd=ROOT,
        input=json.dumps(x or {}),
        text=True,
        capture_output=True,
        env=env,
        timeout=60,
    )
    try:
        out = json.loads(p.stdout)
    except ValueError:
        raise AssertionError((action, p.stdout, p.stderr)) from None
    if fail:
        assert (
            p.returncode == 2
            and fail in out["error"]
            and not out["run"]
            and not out["launch"]
        ), out
    else:
        assert p.returncode == 0, (action, p.stderr, out)
    return out


def race(action, x):
    def call(_):
        try:
            return run(action, x)
        except AssertionError as err:
            assert (
                "WRITE_CONFLICT_OR_UNKNOWN" in str(err)
                or "PENDING_COMMENT" in str(err)
                or "ALREADY_STARTED" in str(err)
                or "SNAPSHOT_CHANGED" in str(err)
            ), str(err)
            return {}

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(call, range(2)))
    flag = "launch" if action == "tick" else "run"
    jobs = [r for r in results if r.get(flag)]
    assert len(jobs) == 1, results
    return jobs[0]


def exercise():
    assert run("tick", fail="USE_QUEUE", live=False)
    assert run("queue", live=False)["status"] == "idle"
    snapshot.write_text(json.dumps(issues))
    preview = run("queue", live=False)
    assert preview["next"]["issue"] == "303" and preview["next"]["role"] == "research", (
        preview
    )
    assert {"101", "202"} <= preview["preview"]["compare_issues"].keys()
    assert not (tmp / "board").exists()
    print("idle -> research", preview["next"], "synthetic related tickets", flush=True)
    first = race("tick", {})
    who = {"job": first["job_id"], "thread": "investigator"}
    assert run("tick")["status"] == "busy"
    assert race("start", who)["run"]
    run("start", who, "ALREADY_STARTED")
    x = who | {
        "comparison": first["job"]["comparison"],
        "method": "dry run only",
        "reference": "VIEW_A",
        "verdict": "different",
        "reason": "test only",
        "scope": ["panel_left"],
    }
    run("finish", x | {"comparison": "stale"}, "RECHECK")
    assert run("finish", x)["state"] == "ready"
    claim = run("tick")
    assert (
        claim["launch"] and claim["job"]["role"] == "worker" and claim["issue"] == "303"
    )
    run("start", {"job": claim["job_id"], "thread": "investigator"}, "INDEPENDENT")
    worker = {"job": claim["job_id"], "thread": "edit-thread"}
    pay = run("start", worker)
    worker.update(grant=pay["grant"])
    assert run("check", worker, live=False)["valid"]
    ext = run("extend", worker | {"scope": ["panel_right"]})
    assert ext["scope"] == ["panel_left", "panel_right"]
    run("check", worker, "STALE_GRANT", live=False)
    worker.update(grant=ext["grant"])
    candidate = {
        "commit": "c" * 40,
        "branch": claim["job"]["branch"],
        "model_sha256": digest(saved),
    }
    worker.update(
        candidate=candidate,
        base=SEED["commit"],
        result="dry run",
        changed=["panel_right"],
        evidence="synthetic only",
    )
    run("finish", worker | {"changed": ["finish"]}, "OUTSIDE_SCOPE")
    assert run("finish", worker)["state"] == "review_wait"
    run("finish", worker, "STALE_JOB")
    review = run("tick")
    assert (
        review["job"]["role"] == "review"
        and review["job"]["evidence"] == "synthetic only"
    )
    reviewer = {"job": review["job_id"], "thread": "judge"}
    run("start", reviewer | {"thread": "edit-thread"}, "INDEPENDENT")
    assert run("start", reviewer)["run"]
    vote = reviewer | {
        "result": "test",
        "verdict": "pass",
        "candidate": candidate,
        "base": SEED["commit"],
    }
    run("finish", vote | {"base": "f" * 40}, "STALE_BASE")
    with saved.open("ab") as stream:
        stream.write(b"tamper")
    run("finish", vote, "MODEL_HASH")
    assert run("tick")["status"] == "busy"
    saved.write_bytes(saved.read_bytes()[:-6])
    accepted = run("finish", vote)
    assert (
        accepted["released"]
        and accepted["advanced"]
        and not accepted["adopted"]
        and not accepted["merged"]
    )
    run("finish", vote, "STALE_JOB")
    q = run("queue", live=False)
    assert q["next"]["issue"] == "202" and q["basis"] == candidate
    assert (
        q["preview"]["base"] == candidate["commit"]
        and q["preview"]["model_sha256"] == candidate["model_sha256"]
    )
    assert not (tmp / "main").exists()
    print(
        "research -> ready -> worker -> extend -> independent review -> follow-up ticket", flush=True
    )
    (tmp / "fail").touch()
    run("tick", fail="WRITE_CONFLICT_OR_UNKNOWN")
    pending = run("queue", live=False)
    assert pending["status"] == "needs_repair"
    run("tick", fail="PENDING_COMMENT")
    run("repair", {"seq": pending["seq"], "sender_stopped": True})
    old = pending["active"]["job"]
    retry = run("resume", {"job": old, "seq": pending["seq"]})
    run("start", {"job": old, "thread": "discard"}, "STALE_JOB")
    who = {"job": retry["job_id"], "thread": "retry"}
    run("start", who)
    failed = run("fail", who | {"reason": "simulated"})
    assert failed["released"]
    run("retry", {"issue": 202, "seq": failed["seq"], "reason": "drill"})
    new = run("tick")
    assert new["issue"] == "202"
    assert run(
        "release", {"job": new["job_id"], "seq": new["seq"], "reason": "cancel drill"}
    )["released"]
    assert run("queue", live=False)["next"]["issue"] == "101"
    print(
        "interrupted post -> repair -> resume -> fail -> retry -> release -> remaining ticket",
        flush=True,
    )


if __name__ == "__main__":
    issues = {str(n): fixture(n) for n in (303, 202, 101)}
    with TemporaryDirectory() as d:
        tmp = Path(d)
        seed = tmp / "seed.blend"
        saved = tmp / "dispatch-models" / ("c" * 40 + ".blend")
        for f in [seed, saved]:
            f.parent.mkdir(parents=True, exist_ok=True)
        # Generate two private factory scenes with no reference inputs.
        subprocess.run(
            [
                "blender",
                "-b",
                "--factory-startup",
                "-t",
                "1",
                "--python-exit-code",
                "1",
                "--python-expr",
                (
                    f"import bpy; bpy.ops.wm.save_as_mainfile(filepath={str(seed)!r});"
                    f"bpy.context.scene.frame_set(2); bpy.ops.wm.save_as_mainfile(filepath={str(saved)!r})"
                ),
            ],
            check=True,
            capture_output=True,
            timeout=35,
        )
        cfg = load().cfg
        cfg["total_limit"] = 1
        cfg["model"]["root"] = str(tmp)
        cfg["model"]["seed"]["model_sha256"] = digest(seed)
        config = tmp / "config.json"
        config.write_text(json.dumps(cfg))
        snapshot = tmp / "issues"
        snapshot.write_text("{}")
        fake = tmp / "gh"
        fake.write_text(
            "#!"
            + sys.executable
            + "\n"
            + (ROOT / "tests" / "dispatch_gh.py").read_text()
        )
        fake.chmod(0o700)
        env = dict(os.environ, PATH=d, GH_CONFIG_DIR=d)
        exercise()
        print(
            "PASS local subprocess drill",
            "synthetic",
        )

