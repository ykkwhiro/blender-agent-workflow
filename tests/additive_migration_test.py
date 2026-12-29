"""Real CLI/fake remote/neutral Blender additive migration and outbox fences."""
import json,subprocess,sys,unittest
from copy import deepcopy
from pathlib import Path
from streaming_intake_test import Streaming
from studio.api import data,jsonfile,digest
from studio.project import Project
from studio.additive_migration import prepare
ROOT=Path(__file__).resolve().parents[1]

class Additive(Streaming):
    def setUp(self):
        super().setUp()
        # Add one existing safe point color channel to the private neutral seed.
        script=self.root/'attribute.py'
        script.write_text("""import bpy,sys,json
sys.path.insert(0,sys.argv[sys.argv.index('--')+1])
from adapters import blender_delta_runner as typed
from pathlib import Path
m=bpy.data.meshes['MeshA'];a=m.color_attributes.new(name='Tint',type='FLOAT_COLOR',domain='POINT')
for v in a.data:v.color=(.2,.3,.4,1)
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath)
Path(sys.argv[sys.argv.index('--')+2]).write_text(json.dumps(dict(users=typed.users(m),topology=typed.hashval(typed.mesh_guard(m)))))
bpy.data.materials['MaterialA'].node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value=.25
bpy.ops.wm.save_as_mainfile(filepath=str(Path(bpy.data.filepath).parent/'mat-worker.blend'))
""")
        meta=self.root/'mesh-meta.json'
        subprocess.run(["blender","-b",str(self.root/'seed.blend'),"-t","1","--disable-autoexec","--python-exit-code","2","-P",str(script),"--",str(ROOT),str(meta)],check=True,capture_output=True)
        cfg=jsonfile(self.config);self.base=cfg["model"]["seed"];self.base["model_sha256"]=digest(self.root/'seed.blend')
        self.config.write_bytes(data(cfg));self.project=Project(cfg)
        self.meta=jsonfile(meta)
    def target(self,source,whole=False):
        c=deepcopy(source.cfg)
        if whole:
            c["model"]["strategy"]="typed_exclusive_v1"
            c["model"]["resources"]={}
            c["scopes"]={}
            c["v2_compatible"]=False
        c["model"]["resources"]["tint"]={"type":"color","data":"MeshA","attribute":"Tint","users":["A"],"indices":[0,1],"max_change":.025,"groups":["color"]}
        c["scopes"]["tint"]=["tint"]
        c["model"]["dynamic_v1"]=dict(meshes={"MeshA":self.meta},max_edit=8,max_halo=32,max_rings=1,max_change=.00025,hair_clearance=.005)
        c["capacity"]["worker"]+=1;c["total_limit"]+=1;c["worker_ids"].append("worker-new")
        target=self.root/'new.json';target.write_bytes(data(c));return target,Project(c)
    def migration(self,src,dst,*opts,fail=None):
        proc=subprocess.run([sys.executable,"-m","studio.additive_migration","--source",str(src),"--target",str(dst),*opts],
                            env=self.env,cwd=ROOT,capture_output=True,text=True,timeout=240)
        r=json.loads(proc.stdout)
        self.assertEqual(proc.returncode,2 if fail else 0,(proc.stdout,proc.stderr))
        if fail:self.assertIn(fail,r["error"])
        return r
    def snapshot(self):
        db=jsonfile(self.root/'db');rev=db["refs"]["refs/"+self.project.state_ref];tree=db["commits"][rev]["tree"]
        return rev,json.loads(db["trees"][tree]["tree"][0]["content"]),db["issues"]
    def switch(self,src,dst):
        prev=(self.root/'db').read_bytes()
        plan=self.migration(src,dst);self.assertFalse(plan["published"])
        self.assertEqual((self.root/'db').read_bytes(),prev)
        opts=("--publish","--expected-plan",plan["plan_sha256"])
        self.migration(src,dst,*opts,fail="PAUSE_AND_PIN_REQUIRED")
        self.assertEqual((self.root/'db').read_bytes(),prev)
        result=self.migration(src,dst,*opts,"--old-launcher-stopped")
        self.assertTrue(result["receipt_verified"])
        proc=subprocess.run([sys.executable,"-m","studio.dispatch","queue","--config",str(src)],env=self.env,cwd=ROOT,capture_output=True,text=True)
        self.assertEqual(proc.returncode,2);self.assertIn("CONFIG_MISMATCH",proc.stdout)
        self.config=dst;self.project=Project(jsonfile(dst))
        self.assertEqual(json.loads(prev)["issues"],jsonfile(self.root/'db')["issues"])
        return plan,result
    def test_add_with_pending_intake_and_ready(self):
        self.initial_findings(6);first=self.publish_one()
        s=self.claim_role("screen");who=self.start_job(s,"screen-one")
        self.cmd("finish",who|dict(comparison=s["job"]["comparison"],verdict="different",target=None,reason="new"))
        r=self.claim_role("research");who=self.start_job(r,"research-one")
        self.cmd("finish",who|dict(comparison=r["job"]["comparison"],verdict="different",reason="fixture",reference="Fixture reference",method="Local material",scope=["mat"],operation_types=["material"]))
        old=self.config;target,project=self.target(self.project)
        rev,board,issues=self.snapshot();self.assertGreater(self.cmd("queue")["outbox"]["waiting"],0)
        before=self.cmd("queue");plan,result=self.switch(old,target)
        after=self.cmd("queue");self.assertEqual(before["records"],after["records"])
        self.assertEqual(before["inspection_events"],after["inspection_events"])
        self.assertEqual(before["outbox"],after["outbox"])
        self.assertEqual(before["basis"],after["basis"])
        self.assertEqual(plan["added_resources"],["tint"])
        # Old prepared work stays ready, receives new worker grant, while the
        # pending outbox can resume with its exact same finding markers.
        w=self.claim_role("worker");self.assertEqual(w["job"]["issue"],first)
        self.assertTrue(self.start_worker(w,"worker-one")["grant"])
        q=self.cmd("queue");self.assertGreater(q["outbox"]["waiting"],0)
        waiting={f["marker"] for e in after["inspection_events"] if e["state"]=="publishing" for f in e["findings"] if f["state"]=="waiting"}
        old_issues=set(jsonfile(self.root/"db")["issues"])
        next_issue=self.publish_one()
        stored=jsonfile(self.root/"db")["issues"]
        self.assertEqual(set(stored)-old_issues,{next_issue})
        self.assertEqual(sum(mark in stored[next_issue]["body"] for mark in waiting),1)
        print("PASS additive color/dynamic/worker migration, retained publishing/outbox and ready issue, old writer fenced")
    def test_legacy_curve_additive_same_ref(self):
        # Seed two independently owned legacy curves before any queue activity.
        script=self.root/"legacy-fixture.py"
        script.write_text("""import bpy
for name in ("Fiber A","Fiber B"):
 c=bpy.data.curves.new(name,"CURVE");c.dimensions="3D"
 s=c.splines.new("NURBS");s.points.add(2);s.order_u=3;s.use_endpoint_u=True
 for i,p in enumerate(s.points):p.co=(0,i*.1,1,1)
 o=bpy.data.objects.new(name+" Object",c);bpy.context.collection.objects.link(o)
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath)
""")
        seed=self.root/"seed.blend"
        subprocess.run(["blender","-b","-t","1","--disable-autoexec",str(seed),"--python-exit-code","2","-P",str(script)],check=True,capture_output=True)
        c=jsonfile(self.config);c["model"]["seed"]["model_sha256"]=digest(seed)
        self.config.write_bytes(data(c));self.project=Project(c);self.base=c["model"]["seed"]
        self.initial_findings(2);first=self.publish_one()
        source=self.config;before=self.cmd("queue")
        c=deepcopy(self.project.cfg)
        for k,name in [("fiber-a","Fiber A"),("fiber-b","Fiber B")]:
            c["model"]["resources"][k]=dict(type="legacy_curve_point",data=name,users=[name+" Object"],groups=[k],indices=[1,2],max_change=.01,max_radius_change=.1)
            c["scopes"][k]=[k]
        target=self.root/"legacy-new.json";target.write_bytes(data(c))
        plan,receipt=self.switch(source,target)
        self.assertEqual(plan["added_resources"],["fiber-a","fiber-b"])
        self.assertTrue(receipt["receipt_verified"])
        after=self.cmd("queue")
        for k in ("records","inspection_events","outbox","basis"):self.assertEqual(before[k],after[k])
        print("PASS same-ref additive legacy Curve migration preserved active basis, existing records and publishing outbox; old config fenced")
    def test_negative_fences(self):
        self.initial_findings(2);first=self.publish_one()
        s=self.project;_,t=self.target(s);snap=self.snapshot()
        # Verified pending intake is allowed; any unknown posting state or
        # unreflected head, active job, unknown quality state, altered scopes
        # or resource dependency must block before any CAS.
        _,original=prepare(s,t,*snap)
        # A change to Issue content alone (no ref/board mutation) changes the
        # pinned migration plan; old plan tokens cannot approve it.
        rev,b,i=deepcopy(snap);i[first]["body"]+="\nUpdated human observation"
        _,changed=prepare(s,t,rev,b,i)
        self.assertNotEqual(changed["issues_sha256"],original["issues_sha256"])
        for label,mut in [
            ("unknown quality",lambda b,i:b.update(quality_pending={"job":"x"})),
            ("active",lambda b,i:b.update(active={"job":{}})),
            ("missing receipt",lambda b,i:i[first]["notes"].clear()),
            ("unregistered",lambda b,i:b["heads"].pop(first)),
        ]:
            rev,b,i=deepcopy(snap);mut(b,i)
            with self.assertRaises(ValueError,msg=label):prepare(s,t,rev,b,i)
        rev,b,i=deepcopy(snap);event=next(e for e in b["inspection_events"].values() if e["state"]=="publishing")
        f=next(f for f in event["findings"] if f["state"]=="waiting")
        f["state"]="posting"
        with self.assertRaisesRegex(ValueError,"DRAIN_OUTBOX_RECONCILE"):prepare(s,t,rev,b,i)
        # The live queue summarizes only publishing events. Migration must
        # reject hidden uncertain/queued findings in EVERY event state.
        for state in ("held","complete","waiting"):
            rev,b,i=deepcopy(snap);event=next(e for e in b["inspection_events"].values() if e["state"]=="publishing")
            event["state"]=state;next(f for f in event["findings"] if f["state"]=="waiting")["state"]="posting"
            with self.assertRaisesRegex(ValueError,"DRAIN_OUTBOX_RECONCILE"):prepare(s,t,rev,b,i)
            dbpath=self.root/"db";original=dbpath.read_bytes();db=json.loads(original)
            tree=db["commits"][rev]["tree"];db["trees"][tree]["tree"][0]["content"]=data(b).decode()
            try:
                dbpath.write_bytes(data(db));before=dbpath.read_bytes()
                self.migration(self.config,self.root/"new.json",fail="DRAIN_OUTBOX_RECONCILE")
                self.assertEqual(dbpath.read_bytes(),before)
            finally:dbpath.write_bytes(original)
            rev,b,i=deepcopy(snap);event=next(e for e in b["inspection_events"].values() if e["state"]=="publishing")
            event["state"]=state
            with self.assertRaises(ValueError):prepare(s,t,rev,b,i)
        # A valid complete event has only compact created receipts, with
        # existing registered Issue marker/head and owner.
        rev,b,i=deepcopy(snap);event=next(e for e in b["inspection_events"].values() if e["state"]=="publishing")
        event["state"]="complete";event["findings"]=[{k:f[k] for k in ("id","state","issue")} for f in event["findings"] if f["state"]=="created"]
        prepare(s,t,rev,b,i)
        for mutation in ("unknown finding","missing marker","missing head","duplicate receipt"):
            r,corrupt,ii=deepcopy((rev,b,i));e=next(e for e in corrupt["inspection_events"].values() if e["state"]=="complete")
            if mutation=="unknown finding":e["findings"][0]["state"]="unknown"
            elif mutation=="missing marker":ii[first]["body"]=ii[first]["body"].split("<!-- workflow-finding:")[0]
            elif mutation=="missing head":corrupt["heads"].pop(first)
            else:e["findings"].append(deepcopy(e["findings"][0]))
            with self.assertRaises(ValueError,msg=mutation):prepare(s,t,r,corrupt,ii)
        # A terminal quality-pending head does not prove the capture stopped.
        from studio.issue_store import decode,encode
        from studio.api import sha
        for state in ("held","reviewed","ready","duplicate","discovered","screened"):
            r,b,i=deepcopy(snap);row=decode(i[first]["notes"][0]["body"],s)
            row.update(state=state,quality_pending=True)
            body=encode(row,s);i[first]["notes"][0]["body"]=body
            b["heads"][first]=sha(body.encode())
            if b["pending"] and b["pending"]["issue"]==first:b["pending"]["body"]=body
            with self.assertRaisesRegex(ValueError,"DRAIN_QUALITY_PENDING"):prepare(s,t,r,b,i)
        for change in ("old resource","old scope","ref","dynamic limits"):
            c=deepcopy(t.cfg)
            if change=="old resource":c["model"]["resources"]["mat"]["groups"]=["changed"]
            elif change=="old scope":c["scopes"]["mat"]=["mat","tint"]
            elif change=="ref":c["state_ref"]="heads/state/other"
            else:
                # Once added, tightening/loosening arbitrary policy is not
                # an additive migration (this case is covered using t as source).
                c["model"]["dynamic_v1"]["max_change"]=.0005
                c["capacity"]["worker"]+=1;c["total_limit"]+=1;c["worker_ids"].append("worker-extra")
                with self.assertRaisesRegex(ValueError,"DYNAMIC_POLICY_CHANGED"):
                    from studio.additive_migration import validate_pair
                    validate_pair(t,Project(c))
                continue
            with self.assertRaises(ValueError):prepare(s,Project(c),*snap)
        c=deepcopy(s.cfg);c["capacity"]["research"]+=1;c["ready_backlog"]+=1;c["total_limit"]+=1
        with self.assertRaisesRegex(ValueError,"ADDITIVE_IDENTITY_FENCE"):
            from studio.additive_migration import validate_pair
            validate_pair(s,Project(c))
        print("PASS unsafe pending / active / old selector changes rejected")
    def test_async_held_quality_rejected_cli(self):
        cfg=jsonfile(self.config);cfg["quality_async_v1"]=True
        self.config.write_bytes(data(cfg));self.project=Project(cfg)
        self.initial_findings(1);n=self.publish_one()
        s=self.claim_role("screen");sw=self.start_job(s,"screen-q")
        self.cmd("finish",sw|dict(comparison=s["job"]["comparison"],verdict="different",target=None,reason="new"))
        r=self.claim_role("research");self.research(r,"mat","q")
        w=self.claim_role("worker");who=self.start_worker(w,"q")
        file=self.root/"mat-worker.blend"
        patch=self.cmd("extract",dict(basis=self.base,scope=["mat"],worker_file=str(file),worker_sha256=digest(file)),tool="studio.delta_cli")["patch"]
        self.cmd("finish",who|dict(base=self.base["commit"],patch=patch,result="fixture",evidence="fixture"))
        review=self.cmd("tick")
        for _ in range(8):
            if review.get("quality_render"):break
            self.assertTrue(review.get("poll"),review);review=self.cmd("tick")
        self.assertTrue(review["quality_render"]);self.assertFalse(review["launch"])
        # Actual async release acknowledges capture_stopped, but the current
        # record has no persisted stopped-proof and retains quality_pending.
        self.cmd("release",dict(job=review["job_id"],seq=review["seq"],reason="fixture pause",capture_stopped=True))
        q=self.cmd("queue");self.assertFalse(q["active_jobs"])
        self.assertEqual(q["records"][n]["state"],"held")
        from studio.issue_store import read_records
        _,board,issues=self.snapshot()
        records,missing=read_records(board,issues,self.project)
        self.assertIsNone(missing)
        self.assertTrue(records[n]["quality_pending"])
        dst,_=self.target(self.project);before=(self.root/"db").read_bytes()
        self.migration(self.config,dst,fail="DRAIN_QUALITY_PENDING")
        self.assertEqual((self.root/"db").read_bytes(),before)
        print("PASS actual asynchronous held quality record rejected before CAS")
    def test_whole_to_hybrid_waiting(self):
        c=jsonfile(self.config);c["model"].pop("resources");c["model"]["strategy"]="whole_blend";c["capacity"]["worker"]=1;c["total_limit"]=sum(c["capacity"].values());c["worker_ids"]=["worker1"];c["scopes"]={"whole":["whole"]};c["v2_compatible"]=False
        self.config.write_bytes(data(c));self.project=Project(c)
        # Initialize old same-ref state with existing waiting inspection event
        # via real claim+release/retry; no reset.
        job=self.claim_role("inspection")
        self.cmd("release",dict(job=job["job_id"],seq=job["seq"],reason="fixture pause"))
        q=self.cmd("queue");event=q["inspection_events"][0]
        self.cmd("retry",dict(event=event["event"],seq=event["seq"],sender_stopped=True,reason="fixture retry"))
        old=self.config;target,_=self.target(self.project,whole=True)
        plan,result=self.switch(old,target)
        q=self.cmd("queue");self.assertEqual(q["inspection_events"][0]["state"],"waiting")
        self.assertEqual(q["basis"],self.base)
        self.assertEqual(self.claim_role("inspection")["job"]["event"],event["event"])
        print("PASS whole-to-hybrid same-ref with waiting inspection retained")
if __name__=="__main__":unittest.main(defaultTest=["Additive.test_add_with_pending_intake_and_ready","Additive.test_negative_fences","Additive.test_async_held_quality_rejected_cli","Additive.test_whole_to_hybrid_waiting"],verbosity=2)
