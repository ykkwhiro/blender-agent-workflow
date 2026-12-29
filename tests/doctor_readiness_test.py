"""Neutral evidence contract regression; simulated GitHub/actors, no provider."""
import base64,json,sys,tempfile,unittest,copy
from datetime import datetime,UTC,timedelta
from pathlib import Path
from unittest.mock import patch
from PIL import Image
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from studio.api import sha,data,digest
from studio.project import load,Project
from studio.issue_store import encode,initial
from studio.monitor import runtime_view,thresholds
from studio.doctor import inspect
from launcher.review_viewer import render

class Store:
    """Only a test adapter, never a claim of real GitHub/provider operation."""
    def __init__(self,p,boards,issues,ref):
        self.p=p;self.boards=boards;self.issues=issues;self.ref=ref
    def snapshot(self):return self.ref,self.boards[self.ref],self.issues
    def board(self):return self.ref,self.boards[self.ref]
    def api(self,path,method="GET"):
        assert method=="GET"
        if path=="":return {"private":True,"full_name":self.p.repository}
        if path=="user":return {"login":self.p.owner}
        if path.startswith("branches/"):
            from urllib.parse import unquote
            branch=unquote(path.removeprefix("branches/"));p=self.boards[self.ref]["basis"]
            assert branch==p["branch"];return {"name":branch,"commit":{"sha":p["commit"]}}
        if path.startswith("contents/queue.json?ref="):
            ref=path.split("=")[-1];return {"content":base64.b64encode(data(self.boards[ref])).decode()}
        if path.startswith("compare/"):
            a,b=path.removeprefix("compare/").split("?")[0].split("...")
            assert int(a,16)<int(b,16)
            return {"status":"ahead","merge_base_commit":{"sha":a}}
        raise AssertionError(path)

class Readiness(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.now=datetime.now(UTC)
        def at(offset):return (self.now+timedelta(seconds=offset)).isoformat()
        self.at=at
        cfg=load().cfg;cfg["model"].update(root=str(self.root),seed_file="seed.blend",candidate_directory="candidates")
        cfg["v2_compatible"]=False
        (self.root/"seed.blend").write_bytes(b"BLENDER-fixture-base")
        (self.root/"candidates").mkdir()
        seed=dict(commit="a"*40,branch="candidate/initial",model_sha256=digest(self.root/"seed.blend"))
        review_job="5"*32
        target=self.root/"candidates"/("b"*40+".blend");target.write_bytes(b"BLENDER-fixture-current")
        candidate=dict(commit="b"*40,branch=cfg["work_prefix"]+review_job,model_sha256=digest(target))
        cfg["model"]["seed"]=seed;cfg["workflow_v1"]={"perspectives":["overall"],"max_findings":3}
        cfg["capacity"].update(inspection=1,screen=1);cfg["total_limit"]=6
        reference=self.root/"reference.png";Image.new("RGB",(4,4)).save(reference)
        condition=dict(name="front",scene="Scene",camera="Camera",lighting="fixed",reference=str(reference),reference_sha256=digest(reference),percentage=100,samples=1)
        cfg["quality_v1"]={"conditions":[condition]}
        self.config=self.root/"project.json";self.config.write_bytes(data(cfg));p=Project(cfg);self.p=p
        self.roles={k:{"kind":"external_actor","adapter_id":"fixture-adapter","source":"dot-runtime"} for k in p.roles}
        folder=self.root/"review-evidence"/review_job;folder.mkdir(parents=True)
        images={}
        for label,basis in (("basis",seed),("candidate",candidate)):
            image=folder/("front-"+label+".png");Image.new("RGB",(4,4)).save(image)
            images[label]={"file":str(image),"sha256":digest(image),"capture":{"camera_guard":"1"*64,"light_guard":"2"*64,"render_guard":"3"*64},
                            "execution":{"adapter":"named-scene-v1","returncode":0,"condition_sha256":sha(data(condition)),"model":basis}}
        quality=dict(basis=seed,candidate=candidate,policy=sha(data(cfg["quality_v1"])),conditions=[dict(condition=condition,images=images)],job=review_job)
        board=initial(p);board["inspection_events"]={};boards={};issues={};proofs=[]
        for i,role in enumerate(("inspection","screen","research","worker","review"),1):
            job=str(i)*32;actor="fixture-actor-"+str(i)
            row={"seq":2*i-1,"job":job,"issue":str(i),"role":role,"thread":actor,"basis":seed,"state":"running","event":"start","at":at(-100)}
            if role=="inspection":
                row["event"]="fixture-event";board["inspection_events"][row["event"]]=copy.deepcopy(row)
            else:
                issues[str(i)]={"notes":[{"user":{"login":p.owner},"body":encode(row,p)}]}
                board["heads"][str(i)]=sha(encode(row,p).encode())
            board["seq"]=2*i-1
            sr=f"{board['seq']:040x}";boards[sr]=copy.deepcopy(board)
            obs={"project":p.identity,"observed_at":at(-90),"coverage":"partial","mode":"normal","actors":[{"job":job,"thread":actor,"role":role,"state":"succeeded"}]}
            start_hash=sha(data(row))
            row.update(seq=2*i,state={"inspection":"complete","screen":"screened","research":"ready","worker":"review_wait","review":"reviewed"}[role],at=at(-80))
            if role=="inspection":board["inspection_events"][row["event"]]=copy.deepcopy(row)
            else:
                row["event"]="finish"
                if role=="review":
                    row.update(candidate=candidate,verdict="pass",quality_receipt=quality)
                    board["basis"]=candidate
                issues[str(i)]["notes"].append({"user":{"login":p.owner},"body":encode(row,p)})
                board["heads"][str(i)]=sha(encode(row,p).encode())
            board["seq"]=2*i
            fr=f"{board['seq']:040x}";boards[fr]=copy.deepcopy(board)
            proofs.append(dict(role=role,job=job,actor=actor,basis=seed,source="dot-runtime",receipt_ref=sr,receipt_sha256=start_hash,observed_at=at(-90),runtime=obs,finish_ref=fr,finish_sha256=sha(data(row))))
        self.ref=fr;self.store=Store(p,boards,issues,fr);self.board=boards[fr]
        self.bundle=dict(version=1,project=p.identity,repository=p.repository,roles_sha256=sha(data(self.roles)),receipts=proofs)
        self.runtime={"project":p.identity,"observed_at":at(-1),"coverage":"complete","mode":"normal","actors":[]}
        view=runtime_view(p,self.runtime,self.now,thresholds({}))
        self.monitor={"read_only":True,"at":at(-1),"findings":[],"metrics":{"project":p.identity,"repository":p.repository,"snapshot_status":"verified","seq":board["seq"],"ref":fr,"basis":candidate,"actual_running":view["actual_running"],"execution_quality":"confirmed","execution_mode":"normal"}}
        self.queue={"project":p.identity,"repo":p.repository,"seq":board["seq"],"basis":candidate,"quality_evidence":{"receipt":quality,"receipt_sha256":sha(data(quality)),"state":"reviewed","at":at(-80)}}
        report=self.root/"review.html";report.write_text(render(self.queue,project=p,generated_at=at(-2),image_root=self.root));report.chmod(0o600)
        self.viewer={"project":p.identity,"repository":p.repository,"basis":candidate,"queue_seq":board["seq"],"state_ref":fr,"generated_at":at(-2),"opened_at":at(-1),"source":"trusted-private-viewer-open","access":"private","read_only":True,"report_path":str(report),"html_sha256":digest(report)}
    def diagnostic(self,**override):
        args=dict(roles=self.roles,github_read=True,runtime=self.runtime,monitoring=self.monitor,viewer=self.viewer,queue=self.queue,role_evidence=self.bundle,trusted_observations=True)
        args.update(override)
        with patch("studio.issue_store.GitHub",return_value=self.store):return inspect(self.config,**args)
    def test_complete_simulated_contract(self):
        result=self.diagnostic()
        self.assertTrue(result["local_preflight"]["ready"],result)
        self.assertTrue(result["operational_readiness"]["ready"],result)
        self.assertTrue(result["ready"])
        self.assertFalse(result["operational_readiness"]["provider_launched_by_doctor"])
        self.assertEqual(set(result["operational_readiness"]["role_proofs"].values()),{"verified"})
    def test_no_self_report_or_stale_or_conflict(self):
        self.assertFalse(self.diagnostic(trusted_observations=False)["ready"])
        self.assertFalse(self.diagnostic(github_read=False)["ready"])
        self.assertFalse(self.diagnostic(role_evidence=None)["ready"])
        for mutate in ("actor","time","hash","basis","runtime","finish"):
            b=copy.deepcopy(self.bundle);r=b["receipts"][2]
            if mutate=="actor":r["actor"]="other"
            elif mutate=="time":r["observed_at"]=self.at(-4000)
            elif mutate=="hash":r["receipt_sha256"]="0"*64
            elif mutate=="basis":r["basis"]=self.board["basis"]
            elif mutate=="runtime":r["runtime"]["actors"]=[]
            else:r["finish_sha256"]="0"*64
            out=self.diagnostic(role_evidence=b)
            self.assertFalse(out["ready"],mutate)
            self.assertEqual(out["operational_readiness"]["role_proofs"]["research"],"unknown",mutate)
    def test_monitor_and_viewer_required_optional(self):
        self.assertFalse(self.diagnostic(monitoring=self.monitor|{"metrics":self.monitor["metrics"]|{"seq":8}})["ready"])
        self.assertFalse(self.diagnostic(viewer=self.viewer|{"html_sha256":"0"*64})["ready"])
        self.assertTrue(self.diagnostic(monitoring=None,viewer=None,require_monitor=False,require_viewer=False)["ready"])
    def test_config_binding_and_current_actor_conflict(self):
        roles=copy.deepcopy(self.roles);roles["worker"]["adapter_id"]="different"
        self.assertFalse(self.diagnostic(roles=roles)["ready"])
        rt=self.runtime|{"actors":[{"job":"9"*32,"thread":"unknown","role":"worker","state":"running"}]}
        self.assertFalse(self.diagnostic(runtime=rt)["ready"])
        self.assertFalse(self.diagnostic(runtime=self.runtime|{"mode":"paused","mode_reason":"fixture pause"})["ready"])
    def test_running_role_must_match_current_observation(self):
        from studio.doctor_evidence import verify_roles
        r=copy.deepcopy(self.bundle["receipts"][3])
        r.pop("finish_ref");r.pop("finish_sha256")
        r["runtime"]["actors"][0]["state"]="running"
        self.store.ref=r["receipt_ref"]
        runtime={"project":self.p.identity,"observed_at":self.at(-1),"coverage":"complete","mode":"normal",
                 "actors":[{"job":r["job"],"thread":r["actor"],"role":r["role"],"state":"running"}]}
        bundle=self.bundle|{"receipts":[r]}
        known=verify_roles(self.p,self.roles,bundle,self.store,self.store.snapshot(),runtime,trusted=True)
        self.assertEqual(known["worker"],"verified")
        missing=verify_roles(self.p,self.roles,bundle,self.store,self.store.snapshot(),runtime|{"actors":[]},trusted=True)
        self.assertEqual(missing["worker"],"unknown")
        self.store.ref=self.ref
        ended=verify_roles(self.p,self.roles,bundle,self.store,self.store.snapshot(),runtime,trusted=True)
        self.assertEqual(ended["worker"],"unknown")
    def test_quality_receipt_canonical_and_actual_hash(self):
        p=Path(self.queue["quality_evidence"]["receipt"]["conditions"][0]["images"]["candidate"]["file"])
        p.write_bytes(p.read_bytes()+b"tamper")
        self.assertFalse(self.diagnostic()["ready"])
if __name__=="__main__":unittest.main(verbosity=2)
