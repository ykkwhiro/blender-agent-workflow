"""Only fake GitHub. Real CLI across claim, review, release and return to typed ops."""
import unittest
import dispatch_delta as fixture
from studio.api import data, jsonfile
from studio.project import Project

class Hybrid(fixture.DeltaTest):
    def setUp(self):
        super().setUp()
        cfg=self.project.cfg
        cfg["model"]["strategy"]="typed_exclusive_v1"
        self.config.write_bytes(data(cfg))
        self.project=Project(cfg)

    def whole(self,claim):
        who=dict(job=claim["job_id"],thread="investigator")
        self.cmd("start",who)
        req=dict(**who,comparison=claim["job"]["comparison"],verdict="different",
                 reason="separate",reference="fixture",method="material",scope=["whole_blend"])
        self.cmd("finish",req|dict(operation_types=["color"]),fail="EXPLICIT_WHOLE_REQUIRED")
        return self.cmd("finish",req|dict(operation_types=["whole_blend"]))

    def test_exclusive(self):
        a,b=self.cmd("tick"),self.cmd("tick")
        self.whole(a)
        self.research(b,"left","b")
        c=self.cmd("tick")
        assert c["job"]["exclusive"]
        n=b["issue"]
        self.assertEqual(self.cmd("queue")["blocked"][n],"reservation_conflict")
        w=self.start_worker(c,"w")
        self.cmd("extend",w|{"scope":["left"]},fail="SCOPE")
        self.assertTrue(self.cmd("check",w)["valid"])
        x=w|dict(result="test",evidence="audit",base=self.base["commit"],changed=["whole_blend"])
        self.cmd("finish",x|dict(patch={}),fail="WHOLE_CANDIDATE_REQUIRED")
        p=self.delta.proposal(self.base,["right"],[dict(resource="right",index=2,value=[1,1,.1])])
        target=self.root/"integration-models"/("c"*40+".blend")
        target.parent.mkdir()
        rep=self.delta.apply(self.base,self.base,["right"],p,target)
        cand=dict(commit="c"*40,branch=c["job"]["branch"],model_sha256=rep["sha256"])
        db=jsonfile(self.root/"db")
        db["commits"][cand["commit"]]=dict(tree="b"*40,parents=[self.base["commit"]])
        db["refs"]["refs/heads/"+cand["branch"]]=cand["commit"]
        (self.root/"db").write_bytes(data(db))
        self.assertFalse(self.cmd("finish",x|dict(candidate=cand))["released"])
        self.assertEqual(self.cmd("queue")["blocked"][n],"reservation_conflict")
        review=self.cmd("tick")
        self.assertEqual(review["job"]["candidate"],cand)
        self.assertEqual(review["job"]["branch"],cand["branch"])
        self.cmd("start",dict(job=review["job_id"],thread=w["thread"]),fail="INDEPENDENT_THREAD_REQUIRED")
        who=dict(job=review["job_id"],thread="reviewer-fixture")
        self.cmd("start",who)
        self.assertEqual(self.cmd("queue")["blocked"][n],"reservation_conflict")
        ok=self.cmd("finish",who|dict(base=self.base["commit"],candidate=cand,verdict="pass",result="ok"))
        self.assertTrue(ok["advanced"] and ok["released"])
        a,b=self.cmd("tick"),self.cmd("tick")
        self.research(a,"left","z")
        self.research(b,"right","y")
        a,b=self.cmd("tick"),self.cmd("tick")
        self.assertTrue(all(o["job"]["role"]=="worker" and o["job"]["base"]==cand["commit"]
                            and not o["job"].get("exclusive") for o in (a,b)))

    def test_component_blocks_whole(self):
        a,b=self.cmd("tick"),self.cmd("tick")
        self.research(a,"left","a")
        self.whole(b)
        c=self.cmd("tick")
        w=self.start_worker(c,"w")
        self.cmd("extend",w|dict(scope=["whole_blend"]),fail="SCOPE")
        self.assertEqual(self.cmd("queue")["blocked"][b["issue"]],"reservation_conflict")
        self.submit(c,w,"left",0,[0,0,.1])
        r=self.cmd("tick")
        who=dict(thread="review",job=r["job_id"])
        self.cmd("start",who)
        self.assertEqual(self.cmd("queue")["blocked"][b["issue"]],"reservation_conflict")
        self.cmd("finish",who|dict(verdict="revise",result="no"))
        self.assertTrue(self.cmd("tick")["job"]["exclusive"])

if __name__=="__main__":unittest.main(verbosity=2)
