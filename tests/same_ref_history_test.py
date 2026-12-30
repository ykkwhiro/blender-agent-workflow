"""Neutral owner receipts, pinned first parents and real dispatcher screening."""
from copy import deepcopy
from pathlib import Path
import unittest
from screen_retry_rehearsal_test import RetryScreen
from studio import same_ref, screen_retry, ledger, durable, direct_worker, additive_migration
from studio.api import data, sha
from studio.dispatch import Queue
from studio.project import Project
from studio.capacity_migration import prepare


class History:
    def __init__(self,source):
        self.project=source.project
        self.issues=source.state["issues"]
        self.chain=[]
        for _,board,_ in reversed(list(source.state_history(source.state["board"]["seq"]))):
            self.append(board)

    def append(self,b):
        parent=self.chain[0][0] if self.chain else None
        rev=sha(data([parent,b]))[:40]
        self.chain.insert(0,(rev,b,parent))

    def snapshot(self):
        return self.chain[0][:2]+(self.issues,)

    def state_history(self,rev):
        return iter(self.chain[next(i for i,r in enumerate(self.chain) if r[0]==rev):])


class Lineage(RetryScreen):
    def bridge(self,h,*,publish=True,dynamic=False):
        old=h.project
        cfg=deepcopy(old.cfg)
        cfg["capacity"]["worker"]+=1
        cfg["total_limit"]+=1
        cfg["worker_ids"].append("worker-"+str(len(cfg["worker_ids"])+1))
        if dynamic:
            cfg["model"]["dynamic_v1"]=dict(meshes={"MeshA":dict(users=["A"],topology="a"*64)},
                max_edit=8,max_halo=32,max_rings=1,max_change=.00025,hair_clearance=.005)
        new=Project(cfg)
        snap=h.snapshot()
        if dynamic:
            b,plan=additive_migration.prepare(old,new,*snap)
            plan["plan_sha256"]=sha(data(plan))
        else:b,plan=prepare(old,new,*snap)
        h.append(b)
        h.project=new
        args=(old,new,h,snap,h.chain[0][0],h.snapshot(),plan,plan["plan_sha256"])
        if publish:same_ref.seal(*args)
        return args

    def held(self):
        self.setup_hold()
        h=History(self.store)
        self.bridge(h)
        return h

    def recover(self,h,n="10"):
        q=Queue(h)
        return screen_retry.recover(q,n,q.rows[n])

    def test_batch(self):
        for i in range(1,25):
            self.issue(i,"[高] example "+str(i),"defect "+str(i))
            self.screen("1" if i>14 else None)
        h=History(self.store)
        self.bridge(h,dynamic=True)
        self.bridge(h)
        for mode in ("migrated","ledger"):
            if mode=="ledger":h.append(ledger.plan(h.project,*h.snapshot()))
            durable.verify_migration_history(h,h.snapshot(),audit_legacy=True)
            q=Queue(h)
            accepted=[int(n) for n,r in q.rows.items() if screen_retry.recover(q,n,r)]
            self.assertEqual(sorted(accepted),list(range(1,15)))
            for i in accepted:
                n=str(i);r=q.rows[n]
                self.assertTrue(direct_worker.proof_valid(q,r|screen_retry.recover(q,n,r)))
            self.assertTrue(all(q.rows[str(i)]["state"]=="duplicate" for i in range(15,25)))
            print(mode,"canonical 14/14, duplicate 0/10")

    def test_unpublished(self):
        self.setup_hold()
        h=History(self.store)
        args=self.bridge(h,publish=False)
        self.assertIsNone(self.recover(h))
        for i,bad in ((4,"a"*40),(7,"0"*64)):
            changed=list(args);changed[i]=bad
            with self.assertRaises(ValueError):same_ref.seal(*changed)
        self.assertIsNone(self.recover(h))

    def test_forgery(self):
        h=self.held()
        self.assertTrue(self.recover(h))
        for pos,field,value in ((1,"project","a"*64),(0,"transition","1"*32),
                 (1,"pending",None),(1,"heads",{}),(0,"seq",100),(1,"active",{"x":{}})):
            with self.subTest(field=field):
                k=deepcopy(h,{id(h.project):h.project});k.chain[pos][1][field]=value
                self.assertIsNone(self.recover(k))
        k=deepcopy(h,{id(h.project):h.project});k.chain.pop(2)
        self.assertIsNone(self.recover(k))
        k=deepcopy(h,{id(h.project):h.project});k.chain[0][1].pop(same_ref.FIELD)
        self.assertIsNone(self.recover(k))
        k=deepcopy(h,{id(h.project):h.project});k.chain[0][1][same_ref.FIELD]["old_config"]="b"*64
        self.assertIsNone(self.recover(k))
        k=deepcopy(h,{id(h.project):h.project});k.chain[0]=("d"*40,)+k.chain[0][1:]
        self.assertIsNone(self.recover(k))

    def test_input_and_receipt(self):
        h=self.held()
        for case in ("subject","note","duplicate","replaced","missing"):
            k=deepcopy(h,{id(h.project):h.project})
            row=k.issues["10"];notes=row["notes"]
            if case=="subject":row["title"]+=" changed"
            if case=="note":notes[0]["body"]+=" corrupted"
            if case=="duplicate":notes.append(dict(notes[0],id=15))
            if case=="replaced":notes[0]["id"]=16
            if case=="missing":notes.pop(0)
            row["comments"]=len(notes)
            with self.subTest(case=case):self.assertIsNone(self.recover(k))
        # A new unrelated ticket does not invalidate an existing decision.
        self.issue(20,"[低] independent","other")
        self.assertTrue(self.recover(h))

    def test_cross_ref_and_older_seal(self):
        h=self.held()
        entry=h.chain[0][1][same_ref.FIELD]
        cfg=deepcopy(h.project.cfg);cfg["state_ref"]="heads/state/other"
        with self.assertRaisesRegex(ValueError,"SAME_REF_SEAL"):
            same_ref.proof(Project(cfg),entry)
        self.bridge(h)
        self.assertTrue(self.recover(h))
        folder=Path(self.tmp.name)/"same-ref-screen-v1"
        next(folder.glob(sha(data(entry))+"-*")).unlink()
        self.assertIsNone(self.recover(h))
        with self.assertRaisesRegex(ValueError,"SAME_REF_SEAL_REQUIRED"):
            durable.verify_migration_history(h,h.snapshot(),audit_legacy=True)

    def test_wrong_first_parent(self):
        self.setup_hold()
        h=History(self.store)
        args=self.bridge(h,publish=False)
        h.chain[0]=h.chain[0][:2]+("3"*40,)
        with self.assertRaisesRegex(ValueError,"SAME_REF_FIRST_PARENT"):
            same_ref.seal(*args)
        self.assertIsNone(self.recover(h))

    def test_damaged_seal(self):
        h=self.held()
        stamp=next((Path(self.tmp.name)/"same-ref-screen-v1").iterdir())
        stamp.write_bytes(data(["bad"]))
        self.assertIsNone(self.recover(h))
        with self.assertRaises(ValueError):durable.verify_migration_history(h,h.snapshot())

    def test_illegal_rewind(self):
        from studio.issue_store import encode
        h=self.held()
        q=Queue(h)
        b=deepcopy(q.board)
        b.update(seq=b["seq"]+1,transition="2"*32)
        fake=dict(q.rows["10"],state="duplicate",match="duplicate",seq=b["seq"])
        body=encode(fake,h.project)
        note=h.issues["10"]["notes"][-1]
        h.issues["10"]["notes"].append(dict(note,id=999999,body=body))
        h.issues["10"]["comments"]+=1
        b["heads"]["10"]=sha(body.encode());b["pending"]=dict(issue="10",body=body)
        h.append(b)
        h.append(dict(q.board,seq=b["seq"]+1,transition="3"*32))
        self.assertIsNone(self.recover(h))

    def test_preflight(self):
        h=self.held()
        with self.assertRaisesRegex(ValueError,"SAME_REF_ALREADY_SEALED"):
            same_ref.preflight(h.project,h.chain[0][1])
        folder=Path(self.tmp.name)/"same-ref-screen-v1"
        folder.chmod(0o755)
        with self.assertRaisesRegex(ValueError,"SAME_REF_DIRECTORY"):
            same_ref.preflight(h.project,h.chain[0][1])
        self.assertIsNone(self.recover(h))

    def test_non_config_boundary(self):
        from studio.issue_store import encode
        h=self.held()
        parent,b,_=h.snapshot()
        before=dict(b,active={"j":dict(issue="10",job="j")})
        target="b"*64
        r=dict(role="review",state="reviewed",event="finish",job="j",verdict="pass",
               issue="10",seq=b["seq"]+1,scope=["whole_blend"],basis=b["basis"],
               candidate=dict(b["basis"],commit="9"*40),dependency_transition=dict(
                   source_identity=b["project"],target_identity=target,expected_ref=parent,
                   plan_sha256="1"*64))
        body=encode(r,h.project)
        after=dict(b,project=target,seq=r["seq"],basis=r["candidate"],
                   pending=dict(issue="10",body=body),heads={"10":sha(body.encode())})
        after.pop(same_ref.FIELD)
        same_ref.edge(h.project,parent,before,"3"*40,after)
        with self.assertRaisesRegex(ValueError,"SAME_REF_UNPROVEN"):
            same_ref.edge(h.project,parent,before,"3"*40,after,screen=True)
        with self.assertRaisesRegex(ValueError,"SAME_REF_WHOLE_BOUNDARY"):
            same_ref.edge(h.project,parent,before,"3"*40,dict(after,heads={}))

    def test_duplicate_rewind(self):
        self.issue(1,"[高] one","first");self.screen()
        self.issue(10,"[高] two","second");self.screen("1")
        h=History(self.store)
        self.bridge(h)
        self.assertIsNone(self.recover(h))
        # An old canonical owner receipt on another issue is not authority.
        q=Queue(h)
        self.assertIsNone(screen_retry.recover(q,"10",q.rows["1"]))


if __name__=="__main__":
    unittest.main(defaultTest=["Lineage."+k for k in Lineage.__dict__ if k.startswith("test_")],verbosity=2)
