"""Real stdio CLI and Blender. Local private-API simulator, no provider."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import tempfile
from studio.api import data, digest, jsonfile, sha
from workflow.transition import state, encode, decode
from workflow.project import Project
ROOT = Path(__file__).resolve().parents[1]
PASS = dict(verdict="pass", local=True, surroundings=True, overall=True,
            instructions=True, within_scope=True, result="fixture comparison")
ASTRA = ("--launch-model", "gpt-6.3-astra")


def issue(n, stage="research-ready", priority="medium", title="issue"):
    return {"number":int(n), "title":title, "body":"問題の本文", "state":"open", "comments":0,
            "labels":[{"name":"workflow:"+stage},{"name":"priority:"+priority},{"name":"external"}]}

STUDY = dict(verdict="studied", reference="Fixture guide", reason="surface response")
PLAN = dict(verdict="ready", method="reduce roughness", acceptance="less diffuse",
            scope=["mat"], operation_types=["material"])


class DirectCLI(unittest.TestCase):
    def prepare(self, archived=0):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        subprocess.run(["blender","-b","-t","1","--disable-autoexec","--python-exit-code","2",
                        "-P",str(ROOT/"tests/block_dispatch_fixture.py"),"--",str(self.root)],
                        check=True,capture_output=True,timeout=60)
        cfg = jsonfile(ROOT/"templates/serial.json")
        cfg["model"]["root"] = str(self.root)
        self.base = dict(commit="a"*40, branch="candidate/initial", model_sha256=digest(self.root/"seed.blend"))
        cfg["model"]["seed"] = self.base
        cfg["quality_v1"]["conditions"][0]["reference"] = str(self.root/"texture.png")
        cfg["quality_v1"]["conditions"][0]["reference_sha256"] = digest(self.root/"texture.png")
        self.config = self.root/"config.json"
        self.config.write_bytes(data(cfg))
        self.project = Project(cfg)
        self.current = self.root/"project_current.json"
        self.current.write_bytes(data(dict(project=self.project.identity,basis=self.base)))
        self.rules = self.root/"workflow_policy.json"
        self.rules.write_bytes(data(dict(project=self.project.identity,instructions="Improve cube",
            actors=dict(i="inspection",a="research",b="plan",c="edit",d="review"),
            scopes=["mat"], operation_types=["material"])))
        fake = self.root/"gh"
        fake.write_text("#!"+sys.executable+"\n"+(ROOT/"tests/serial_gh.py").read_text())
        fake.chmod(0o700)
        self.env = dict(os.environ, PATH=str(self.root)+":"+os.environ["PATH"])
        self.trace = self.root/"trace"
        self.trace.touch()
        self.work = self.root/"assigned"
        self.work.mkdir()
        (self.root/"inspection-inputs-v1").mkdir()
        (self.root/"inspection-inputs-v1/guide.txt").write_bytes(b"cube")
        rows = {str(i): issue(i,priority="high" if i==1 else "medium") |
                dict(notes=[],body="Surface\n参照: guide.txt",state="closed" if i>2 else "open")
                for i in range(1,3+archived)}
        db = dict(refs={"refs/heads/"+self.base["branch"]:self.base["commit"]},
                  trees={},commits={self.base["commit"]:dict(tree="b"*40,parents=[])}, issues=rows)
        (self.root/"db").write_bytes(data(db))

    def db(self):
        return jsonfile(self.root/"db")["issues"]

    def start(self, actor, role, *extra):
        p = subprocess.Popen([sys.executable, "-B", "-m", "workflow", "--live",
                              "--same-work", "--config", str(self.config), "--workspace", str(self.work),
                              "--actor", actor, "--stage", role, *extra],
                             env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        def stop():
            if p.poll() is None:
                p.kill()
            p.wait()
            for stream in (p.stdin,p.stdout,p.stderr):
                stream.close()
        self.addCleanup(stop)
        return p

    def read(self, p):
        line = p.stdout.readline()
        if not line:
            self.fail(p.stderr.read())
        return json.loads(line)

    def ticket(self, p, n, status="ticket"):
        msg = self.read(p)
        self.assertEqual((msg["status"], msg.get("issue")), (status,str(n)), msg)
        folder = Path(msg["folder"])
        self.assertEqual(digest(folder/"context.json"), msg["context_sha256"])
        ctx = jsonfile(folder/"context.json")
        self.assertEqual(ctx["job"], msg["job"])
        self.assertEqual(ctx["issue"], n)
        self.assertEqual(digest(folder/"model.blend"), ctx["model_sha256"])
        for item in ctx["materials"]:
            self.assertEqual(digest(folder/item["sha256"]), item["sha256"])
        self.assertEqual(ctx["allow_edit"], ctx["role"]=="edit")
        self.assertFalse({"history", "comments", "artifact", "actor", "model"} & ctx.keys())
        return msg, ctx

    def send(self, p, msg, answer):
        p.stdin.write(data(dict(job=msg["job"], context_sha256=msg["context_sha256"],
                                answer=answer)).decode()+"\n")
        p.stdin.flush()

    def done(self, p, error=None):
        code = p.wait(timeout=60)
        err = p.stderr.read()
        if error:
            self.assertNotEqual(code, 0)
            self.assertIn(error, err)
        else:
            self.assertEqual(code, 0, err)
        self.assertEqual(p.stdout.read(), "")

    def single(self, actor, role, answer, after):
        p = self.start(actor,role,"--once")
        msg, ctx = self.ticket(p,1)
        self.send(p,msg,answer)
        self.assertEqual(self.read(p)["stage"],after)
        self.done(p)
        return ctx

    def test_staged_context_changed(self):
        self.prepare()
        p = self.start("a", "research", "--once")
        msg, ctx = self.ticket(p, 1)
        path = Path(msg["folder"])/"context.json"
        before = self.db()["1"]
        original = path.read_bytes()
        path.write_bytes(data(dict(ctx, body="Different observation")))
        self.send(p, msg, STUDY)
        self.done(p, "CONTEXT_CHANGED")
        self.assertEqual(self.db()["1"], before)

        for changed in (True, False):
            if not changed:
                path.write_bytes(original)
            p = self.start("a", "research", "--resume", msg["operation"], "--once")
            self.assertEqual(self.read(p), dict(msg, status="awaiting_result"))
            self.send(p, msg, STUDY)
            if changed:
                self.done(p, "CONTEXT_CHANGED")
                self.assertEqual(self.db()["1"], before)
            else:
                self.assertEqual(self.read(p)["stage"], "plan-ready")
                self.done(p)

    def edit(self, *extra):
        p = self.start("c","edit","--once",*extra)
        msg,ctx = self.ticket(p,1)
        f = self.root/"mat-worker.blend"
        request = dict(basis=ctx["basis"],scope=["mat"],worker_file=str(f),worker_sha256=digest(f))
        out = subprocess.check_output([sys.executable,"-B","-m","workflow.delta","extract",
            "--config",str(self.config)], input=data(request), env=self.env)
        self.send(p,msg,dict(result="changed", evidence="cube", patch=json.loads(out)["patch"],editing_stopped=True))
        self.assertEqual(self.read(p)["stage"],"review-ready")
        self.done(p)
        return ctx

    def through_plan(self):
        self.prepare()
        self.single("a","research",STUDY,"plan-ready")
        self.single("b","plan",PLAN,"edit-ready")

    def test_two_file_adoption(self):
        from workflow.settings import export
        self.prepare()
        dest = self.root / "settings"
        export(self.config, self.work, dest)
        self.config = dest / "launch-map.json"
        self.rules.rename(self.root / "unused-policy.json")
        self.single("a","research",STUDY,"plan-ready")
        self.single("b","plan",PLAN,"edit-ready")
        self.assert_adoption()

    def test_auto_adoption(self):
        self.through_plan()
        self.assert_adoption()

    def assert_adoption(self):
        self.edit()
        p = self.start("a","research")
        self.assertEqual(self.read(p),dict(status="handoff",role="review"))
        self.done(p)
        ctx = self.single("d","review",PASS,"completed")
        images = {r["id"]:r["sha256"] for r in ctx["materials"]}
        self.assertNotEqual(images["front.basis"],images["front.candidate"])
        self.assertEqual(images["front.reference"],digest(self.root/"texture.png"))
        current = jsonfile(self.current)["basis"]
        self.assertEqual(current["model_sha256"],ctx["model_sha256"])
        self.assertEqual(digest(self.root/"seed.blend"),self.base["model_sha256"])
        self.assertEqual(self.db()["1"]["state"], "closed")
        self.assertEqual(len(self.db()),2)
        print("adopted",current["model_sha256"],"previous",self.base["model_sha256"])

    def test_retry(self):
        self.through_plan()
        self.edit()
        why = dict(verdict="revise",reason="adjust surface")
        self.single("d","review",why,"edit-ready")
        p = self.start("c","edit","--once")
        self.assertEqual(self.read(p),dict(status="handoff",role="research"))
        self.done(p)
        self.change(lambda rows: rows["2"].update(state="closed"))
        self.assertEqual(self.once("c","edit")["status"],"model_mismatch")
        self.assertEqual(self.edit(*ASTRA)["feedback"]["reason"],why["reason"])
        self.single("d","review",why,"held")
        self.assertEqual(jsonfile(self.current)["basis"],self.base)

    def change(self, fn):
        db = jsonfile(self.root/"db")
        fn(db["issues"])
        (self.root/"db").write_bytes(data(db))

    def once(self, actor, role, *extra):
        p = self.start(actor,role,"--once",*extra)
        answer = self.read(p)
        self.done(p)
        return answer

    def test_held_and_inspection(self):
        self.prepare()
        def held(rows):
            for row in rows.values():
                row["labels"][0]["name"] = "workflow:held"
        self.change(held)
        p = self.start("i","issue")
        for n in ("1","2"):
            msg = self.read(p)
            self.assertEqual((msg["status"],msg["issue"]),("reconsider",n))
            self.change(lambda rows: rows[n]["notes"].append(dict(user={"login":self.project.owner},
                        body="<!-- work-note -->\nCannot edit yet")))
            p.stdin.write(json.dumps(dict(issue=n,model_sha256=msg["model_sha256"],resume=False))+"\n")
            p.stdin.flush()
        create = self.read(p)
        self.done(p)
        self.assertEqual(create["status"],"create_inspection")
        # Simulate the Work connector creating the requested single inspection.
        def add(rows):
            rows["3"] = issue(3) | dict(notes=[],body=create["body"],title=create["title"],
                                      labels=[dict(name=x) for x in create["labels"]])
        self.change(add)
        p = self.start("i","issue","--once")
        msg,ctx = self.ticket(p,3)
        self.send(p,msg,dict(created_issues=[]))
        self.assertEqual(self.read(p)["stage"],"completed")
        self.done(p)
        self.assertEqual(self.once("i","issue")["status"],"idle")
        for n in ("1","2"):
            self.assertEqual(len(self.db()[n]["notes"]),2)

    def test_reopen_once(self):
        self.prepare()
        self.change(lambda rows: rows.update({"1": issue(1,"held")|dict(notes=[]),
                                              "2": issue(2)|dict(state="closed",notes=[])}))
        p = self.start("i","issue","--once")
        msg = self.read(p)
        p.stdin.write(json.dumps(dict(issue="1",model_sha256=msg["model_sha256"],resume=True))+"\n")
        p.stdin.flush()
        self.assertEqual(self.read(p)["stage"],"research-ready")
        self.done(p)
        self.single("a","research",dict(verdict="hold",reason="same evidence"),"held")
        self.assertEqual(self.once("i","issue")["status"],"create_inspection")

    def test_routing_and_stop(self):
        self.prepare(500)
        self.single("a","research",STUDY,"plan-ready")
        # Existing plan takes precedence even if the other research is higher priority.
        def flip(rows):
            next(x for x in rows["1"]["labels"] if x["name"].startswith("priority:"))["name"]="priority:low"
            rows["2"]["labels"][1]["name"]="priority:high"
        self.change(flip)
        self.assertEqual(self.once("a","research"),dict(status="handoff",role="plan"))
        self.single("b","plan",PLAN,"edit-ready")
        p = self.start("c","edit","--once")
        msg,_ = self.ticket(p,1)
        p.stdin.close()
        self.assertEqual(self.read(p)["status"],"awaiting_confirmed_stop")
        self.done(p)
        self.assertEqual(self.once("a","research")["status"],"busy")
        opts = ("--resume",msg["operation"])
        self.assertEqual(self.once("c","edit",*opts,*ASTRA)["status"],"model_mismatch")
        p = self.start("c","edit","--once",*opts)
        self.ticket(p,1,"awaiting_result")
        self.send(p,msg,dict(verdict="hold",reason="stop",editing_stopped=True))
        self.assertEqual(self.read(p)["stage"],"held")
        self.done(p)
        trace = self.trace.read_text()
        for name in ("issues/2","issues/comments","queue.json","issues?state=all","matching-refs"):
            self.assertNotIn(name,trace)

    def test_missing_role_and_scope(self):
        self.prepare()
        policy = jsonfile(self.rules)
        del policy["actors"]["a"]
        self.rules.write_bytes(data(policy))
        self.assertEqual(self.once("i","issue"),dict(status="unavailable",role="research"))
        policy["actors"]["a"]="research"
        self.rules.write_bytes(data(policy))
        self.single("a","research",STUDY,"plan-ready")
        self.single("b","plan",dict(PLAN,scope=["whole_blend"]),"held")
        self.assertIn("CONSULT_OWNER",self.db()["1"]["notes"][-1]["body"])

    def test_read_failure_is_not_idle(self):
        self.prepare()
        gh = self.root/"gh"
        gh.write_text("#!/bin/sh\nexit 1\n")
        self.done(self.start("i","issue","--once"), "GITHUB_READ_FAILED")
        self.assertEqual(self.db()["1"]["notes"], [])

    def restricted_head(self, first, second):
        self.prepare()
        self.rules.write_bytes(data(jsonfile(self.rules) | dict(astra_only=[str(first)])))
        def seed(rows):
            rows.clear()
            rows[str(second)] = issue(second)|dict(notes=[])
        self.change(seed)
        for actor,role,answer in [("a","research",STUDY),("b","plan",PLAN)]:
            p = self.start(actor,role,"--once")
            msg,_ = self.ticket(p,second)
            self.send(p,msg,answer)
            self.assertEqual(self.read(p)["status"],"finished")
            self.done(p)
        self.change(lambda rows: rows.update({str(first):issue(first,"edit-ready")|dict(notes=[])}))

    def test_skip_restricted_edit(self):
        self.restricted_head(1,2)
        before = self.db()["1"]
        self.trace.write_text("")
        p = self.start("c","edit","--once")
        msg,_ = self.ticket(p,2)
        self.send(p,msg,dict(verdict="hold",reason="stop",editing_stopped=True))
        self.assertEqual(self.read(p)["stage"],"held")
        self.done(p)
        self.assertEqual(self.db()["1"],before)
        self.assertNotIn("issues/1/",self.trace.read_text())

    def test_resume_after_claim_before_label(self):
        self.restricted_head(35,68)
        before = self.db()["35"]
        terra = ("--launch-model","terra","--once")
        (self.root/"fail-label").touch()
        self.done(self.start("c","edit",*terra), "WRITE_CONFLICT_OR_UNKNOWN issues/68")
        row = self.db()["68"]
        self.assertEqual(state(row)[0],"edit-ready")
        claim = decode(row["notes"][-1]["body"])
        self.assertEqual(claim["kind"],"claim")
        resume = ("--resume",claim["operation"])
        self.assertEqual(self.once("c","edit",*ASTRA,*resume)["status"],"model_mismatch")
        p = self.start("c","edit",*terra,*resume)
        msg,_ = self.ticket(p,68)
        self.assertEqual(msg["operation"],claim["operation"])
        self.assertEqual(state(self.db()["68"])[0],"edit-running")
        self.send(p,msg,dict(verdict="hold",reason="test complete",editing_stopped=True))
        self.assertEqual(self.read(p)["stage"],"held")
        self.done(p)
        self.assertEqual(self.db()["35"],before)
        self.assertEqual(sum(decode(c["body"])["kind"]=="claim"
                             for c in self.db()["68"]["notes"]),3)
