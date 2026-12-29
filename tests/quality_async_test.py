"""Actual CLI, actual trusted fixture renderer and fake remote: asynchronous quality."""
import json,sys,subprocess,time,unittest
from pathlib import Path
from block_dispatch import BlockTest,ROOT,Project,ModelBasis,Delta,data,digest

class QualityAsync(BlockTest):
    def setUp(self):
        super().setUp()
        cfg=json.loads(self.config.read_text())
        cfg["quality_async_v1"]=True
        runner=ROOT/"tests/quality_render_adapter_fixture.py"
        # Controlled pause outside writer: the actual renderer starts only when
        # the test proves a separate research claim/start can complete.
        wrapper=self.root/"wait-render.py"
        wrapper.write_text("import os,sys,time\nfrom pathlib import Path\nroot=Path(__file__).parent\n(root/'render-started').touch()\nwhile not (root/'render-go').exists():time.sleep(.03)\nos.execv(sys.executable,[sys.executable,sys.argv[1]])\n")
        cfg["quality_v1"]={"conditions":[dict(name="front",scene="Scene",camera="Fixture Camera",lighting="fixed",reference=str(self.root/"texture.png"),reference_sha256=digest(self.root/"texture.png"),percentage=100,samples=1)],
                           "adapter":{"argv":[sys.executable,str(wrapper),str(runner)],"timeout_s":180,"files":[{"path":str(wrapper),"sha256":digest(wrapper)},{"path":str(runner),"sha256":digest(runner)}]}}
        c0=dict(cfg);c0.pop("quality_async_v1");self.assertEqual(Project(c0).identity,Project(cfg).identity)
        self.config.write_bytes(data(cfg));self.project=Project(cfg);self.model=ModelBasis(self.project);self.delta=Delta(self.project,self.model)

    def prepare_review(self):
        a=self.cmd("tick");self.research(a,"mat","a")
        w=self.cmd("tick");self.assertEqual(w["job"]["role"],"worker")
        who=self.start_worker(w,"a");file=self.root/"mat-worker.blend"
        patch=self.cmd("extract",dict(basis=self.base,scope=["mat"],worker_file=str(file),worker_sha256=digest(file)),tool="studio.delta_cli")["patch"]
        self.cmd("finish",who|dict(base=self.base["commit"],patch=patch,result="fixture",evidence="fixture"))
        r=self.cmd("tick")
        self.assertEqual(r["job"]["role"],"review")
        self.assertTrue(r["quality_render"]);self.assertFalse(r["launch"]);self.assertFalse(r["run"])
        self.assertTrue(r["job"]["quality_pending"]);self.assertNotIn("quality_receipt",r["job"])
        self.assertEqual(self.cmd("queue")["active_jobs"][0]["quality_pending"],True)
        return r

    def actual_capture(self,r):
        args=[sys.executable,"-m","studio.dispatch","quality-render","--config",str(self.config),"--live"]
        proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=ROOT,env=self.env)
        proc.stdin.write(data(dict(job=r["job_id"])));proc.stdin.close();proc.stdin=None
        self.addCleanup(lambda:proc.kill() if proc.poll() is None else None)
        stop=time.monotonic()+35
        while not (self.root/"render-started").exists() and time.monotonic()<stop:
            if proc.poll() is not None:break
            time.sleep(.05)
        self.assertIsNone(proc.poll());self.assertTrue((self.root/"render-started").exists())
        return proc

    def test_quality_capture_does_not_block_writer(self):
        r=self.prepare_review();job=r["job_id"]
        self.cmd("start",dict(job=job,thread="review"),fail="QUALITY_CAPTURE_PENDING")
        self.cmd("quality-ready",dict(job=job,receipt={"fake":True}),fail="QUALITY_ACTION_FIELDS")
        self.cmd("quality-ready",dict(job=job),fail="QUALITY_CAPTURE_NOT_READY")
        proc=self.actual_capture(r)
        before=self.cmd("queue")["seq"]
        other=self.cmd("tick");self.assertEqual(other["job"]["role"],"research")
        self.assertTrue(self.cmd("start",dict(job=other["job_id"],thread="parallel-research"))["run"])
        self.assertIsNone(proc.poll())
        after=self.cmd("queue")["seq"];self.assertGreater(after,before)
        (self.root/"render-go").touch()
        stdout,stderr=proc.communicate(timeout=180);capture=json.loads(stdout)
        self.assertEqual(proc.returncode,0,(capture,stderr.decode()));self.assertTrue(capture["captured"])
        self.assertEqual(self.cmd("queue")["seq"],after)
        receipt=self.root/"review-evidence"/job/"completed-receipt.json";self.assertTrue(receipt.is_file())
        self.assertEqual(digest(receipt),capture["receipt_sha256"])
        rec=json.loads(receipt.read_text());image=Path(rec["conditions"][0]["images"]["candidate"]["file"]);raw=image.read_bytes()
        image.write_bytes(raw+b"tamper")
        self.cmd("quality-ready",dict(job=job),fail="QUALITY_IMAGE_CHANGED")
        image.write_bytes(raw)
        ready=self.cmd("quality-ready",dict(job=job));self.assertEqual(ready["event"],"quality_ready")
        self.assertTrue(ready["launch"]);self.assertEqual(ready["job"]["quality_receipt_sha256"],capture["receipt_sha256"])
        self.cmd("quality-ready",dict(job=job),fail="QUALITY_JOB_NOT_PENDING")
        who=dict(job=job,thread="review")
        self.assertTrue(self.cmd("start",who)["run"])
        done=who|dict(base=ready["job"]["base"],candidate=ready["job"]["candidate"],verdict="pass",result="fixture")
        self.cmd("finish",done,fail="QUALITY_RECEIPT_REQUIRED")
        result=self.cmd("finish",done|{"quality_receipt_sha256":capture["receipt_sha256"]})
        self.assertTrue(result["advanced"])
        self.assertEqual(result["basis"],ready["job"]["candidate"])
        print("PASS asynchronous render held while independent writer claim/start committed; exact receipt and tamper checks")
 
    def test_resume_invalidates_old_job(self):
        r=self.prepare_review();old=r["job_id"]
        (self.root/"render-go").touch()
        a=self.cmd("quality-render",dict(job=old));self.assertTrue(a["captured"])
        self.cmd("resume",dict(job=old,seq=r["seq"]),fail="CONFIRM_QUALITY_CAPTURE_STOPPED")
        newer=self.cmd("resume",dict(job=old,seq=r["seq"],capture_stopped=True));new=newer["job_id"]
        self.assertNotEqual(old,new);self.assertTrue(newer["quality_render"]);self.assertFalse(newer["launch"])
        self.cmd("quality-ready",dict(job=old),fail="QUALITY_JOB_NOT_PENDING")
        self.cmd("quality-ready",dict(job=new),fail="QUALITY_CAPTURE_NOT_READY")
        self.cmd("start",dict(job=new,thread="review"),fail="QUALITY_CAPTURE_PENDING")
        a2=self.cmd("quality-render",dict(job=new));self.assertTrue(a2["captured"]);self.assertNotEqual(a["receipt_sha256"],a2["receipt_sha256"])
        b=self.cmd("quality-ready",dict(job=new));self.assertTrue(b["launch"])
        print("PASS resumed job cannot use former receipt, new capture verified")

if __name__=="__main__":unittest.main(defaultTest=["QualityAsync.test_quality_capture_does_not_block_writer","QualityAsync.test_resume_invalidates_old_job"],verbosity=2)
