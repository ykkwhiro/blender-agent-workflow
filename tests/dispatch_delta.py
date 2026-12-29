"""Actual dispatcher CLI + actual Blender 4.3; fake remote only. No production I/O."""
import unittest, tempfile, os, sys, subprocess,json,copy,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from studio.api import data,digest
from studio.project import Project
from studio.basis import ModelBasis
from adapters.blender_delta import Delta
from dispatch_drill import fixture

class DeltaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        cls.basefile=Path(cls.temp.name)/"fixture.blend"
        subprocess.run(["blender","-b","-t","1","--disable-autoexec","--python-exit-code","2","--python",str(ROOT/"tests/blender_delta_fixture.py"),"--",str(cls.basefile)],check=True,capture_output=True,timeout=60)
    @classmethod
    def tearDownClass(cls): cls.temp.cleanup()

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); shutil.copyfile(self.basefile,self.root/"seed.blend")
        cfg=json.loads((ROOT/"templates/dispatch-component.json").read_text())
        cfg["model"]["root"]=str(self.root)
        base={"commit":"a"*40,"branch":"candidate/initial","model_sha256":digest(self.root/"seed.blend")}
        cfg["model"]["seed"]=base;self.base=base
        def mesh(typ,idx,group,**x): return dict(type=typ,data="Head",users=["HeadA","HeadB"],indices=idx,groups=[group],max_change=.5,**x)
        cfg["model"]["resources"]={
            "left":mesh("mesh_vertex",[0],"left"),"right":mesh("mesh_vertex",[2],"right"),
            "same":mesh("shape_key",[0],"key",key="Smile"),
            "tied":mesh("mesh_vertex",[1],"left"),
            "color":mesh("color",[1],"shade",attribute="Tint"),
            "hair":{"type":"hair_point","data":"Hair","users":["HairObject"],"indices":[1],"groups":["hair"],"max_change":.5},
            "object":{"type":"object_location","data":"Accessory","indices":[0],"groups":["object"],"max_change":.5}}
        cfg["scopes"]={k:[k] for k in cfg["model"]["resources"]}
        self.config=self.root/"config.json";self.config.write_bytes(data(cfg));self.project=Project(cfg)
        self.model=ModelBasis(self.project);self.delta=Delta(self.project,self.model)
        fake=self.root/"gh";fake.write_text("#!"+sys.executable+"\n"+(ROOT/"tests/dispatch_delta_gh.py").read_text());fake.chmod(0o700)
        self.env=dict(os.environ,PATH=str(self.root)+":"+os.environ["PATH"],PYTHONDONTWRITEBYTECODE="1")
        issues={str(n):fixture(n) for n in [1,2,3,4]}
        for i in issues.values(): i["user"]["login"]=cfg["owner"]
        db={"refs":{"refs/heads/"+base["branch"]:base["commit"]},"commits":{base["commit"]:{"tree":"b"*40,"parents":[]}},"trees":{"b"*40:{}}, "issues":issues}
        (self.root/"db").write_bytes(data(db))

    def cmd(self,action,x=None,fail=None,tool="studio.dispatch"):
        args=[sys.executable,"-m",tool,action,"--config",str(self.config)]
        if tool=="studio.dispatch" and action not in ("capabilities","queue","check"): args+=["--live"]
        result=subprocess.run(args,input=data(x or {}),capture_output=True,cwd=ROOT,env=self.env,timeout=180)
        out=json.loads(result.stdout)
        if fail:
            self.assertEqual(result.returncode,2,out)
            self.assertIn(fail,out["error"])
        else: self.assertEqual(result.returncode,0,(out,result.stderr.decode()))
        return out

    def research(self,claim,scope,tag):
        who={"job":claim["job_id"],"thread":"research"+tag}
        self.cmd("start",who)
        self.cmd("finish",who|{"comparison":claim["job"]["comparison"],"verdict":"different","reason":"fixture",
                               "reference":"fixture","method":"typed","scope":[scope],"operation_types":[self.project.model["resources"][scope]["type"]]})
    def start_worker(self,claim,tag):
        who={"job":claim["job_id"],"thread":"worker"+tag}
        return who|{"grant":self.cmd("start",who)["grant"]}
    def submit(self,claim,who,resource,index,value):
        patch=self.cmd("proposal",{"basis":self.base,"scope":claim["job"]["scope"],
                         "desired":[{"resource":resource,"index":index,"value":value}]},tool="studio.delta_cli")
        self.cmd("finish",who|{"base":claim["job"]["base"],"patch":patch,"result":"fixture","evidence":"fixture"})
        return patch
    def review(self,old_candidate=None):
        r=self.cmd("tick");self.assertEqual(r["job"]["role"],"review")
        who={"job":r["job_id"],"thread":"review-"+r["job_id"][:5]}
        self.cmd("start",who)
        val={"base":r["job"]["base"],"candidate":r["job"]["candidate"],"verdict":"pass","result":"fixture"}
        if old_candidate is not None: self.cmd("finish",who|val|{"candidate":old_candidate},fail="NO_MATCHING_CANDIDATE")
        result=self.cmd("finish",who|val);self.assertTrue(result["advanced"])
        return result["basis"]

    def test_parallel_latest_reviewer(self):
        a=self.cmd("tick"); b=self.cmd("tick")
        self.research(a,"left","a");self.research(b,"right","b")
        w1=self.cmd("tick");w2=self.cmd("tick")
        self.assertEqual(w1["job"]["base"],w2["job"]["base"])
        self.assertEqual(w1["job"]["role"],"worker");self.assertEqual(w2["job"]["role"],"worker")
        scopes={w1["job"]["scope"][0]:(w1,self.start_worker(w1,"1")),w2["job"]["scope"][0]:(w2,self.start_worker(w2,"2"))}
        left,wl=scopes["left"];right,wr=scopes["right"]
        self.cmd("extend",wl|{"scope":["same","right"]},fail="RESERVATION_CONFLICT")
        self.submit(right,wr,"right",2,[1,1,.1])
        first=self.review()
        self.assertTrue(self.cmd("check",wl)["valid"])
        self.submit(left,wl,"left",0,[0,0,.1])
        second=self.review(old_candidate=first)
        state=self.delta.run(second)
        self.assertAlmostEqual(state["right"]["values"]["2"][0][2],.1,places=6)
        self.assertAlmostEqual(state["left"]["values"]["0"][0][2],.1,places=6)
        self.assertAlmostEqual(state["same"]["values"]["0"][0][2],.3,places=6)
        self.assertAlmostEqual(state["same"]["values"]["0"][1][2],.4,places=6)
        a=self.cmd("tick")
        self.assertEqual(a["job"]["role"],"research")
        who={"job":a["job_id"],"thread":"unsupported"}
        self.cmd("start",who)
        result=self.cmd("finish",who|{"comparison":a["job"]["comparison"],"verdict":"different","reason":"fixture","reference":"fixture","method":"new key","scope":["same"],"operation_types":["new_shape_key"]})
        self.assertEqual(result["state"],"held")


    def test_typed_rebase_and_rejections(self):
        pre=self.cmd("preflight",self.base,tool="studio.delta_cli")
        self.assertEqual(set(pre["types"]),{"mesh_vertex","shape_key","color","hair_point","object_location"})
        # Two independent edits, reverse order from CLI pipeline, relative-key descendants preserved.
        p=self.delta.proposal(self.base,["left"],[{"resource":"left","index":0,"value":[0,0,.1]}])
        q=self.delta.proposal(self.base,["right"],[{"resource":"right","index":2,"value":[1,1,.1]}])
        def merge(basis,scope,patch,letter):
            path=self.root/"integration-models"/(letter*40+".blend");path.parent.mkdir(exist_ok=True)
            rep=self.delta.apply(self.base,basis,scope,patch,path)
            return {"commit":letter*40,"branch":"work/component-"+letter*32,"model_sha256":rep["sha256"]}
        first=merge(self.base,["left"],p,"c"); second=merge(first,["right"],q,"d")
        self.assertAlmostEqual(self.delta.run(second)["left"]["values"]["0"][0][2],.1,places=6)
        with self.assertRaisesRegex(ValueError,"REBASE_CONFLICT"): merge(first,["left"],p,"e")
        with self.assertRaisesRegex(ValueError,"REBASE_CONFLICT"):
            r=self.delta.proposal(self.base,["tied"],[{"resource":"tied","index":1,"value":[1,0,.1]}])
            merge(first,["tied"],r,"e")
        with self.assertRaisesRegex(ValueError,"OUTSIDE_SCOPE"):
            self.delta.validate(self.base,["right"],p)
        bad=copy.deepcopy(p);bad["operations"][0]["old"]=[]
        with self.assertRaisesRegex(ValueError,"OLD_VALUE"):self.delta.validate(self.base,["left"],bad)
        bad=copy.deepcopy(p);bad["operations"][0]["arbitrary"]=True
        with self.assertRaisesRegex(ValueError,"UNKNOWN_EDIT"):self.delta.validate(self.base,["left"],bad)
        with self.assertRaisesRegex(ValueError,"MODEL_HASH"):
            self.delta.run(second|{"model_sha256":"9"*64})
        # Test independent supported types actual data; no whole candidate accepted.
        self.assertIn("point:mesh-point:Head:0",self.project.resources_for(["left"]))
        self.assertIn("point:mesh-point:Head:0",self.project.resources_for(["same"]))
        z=self.delta.proposal(self.base,["same","color","hair","object"],[
            {"resource":"same","index":0,"value":[0,0,.25]},
            {"resource":"color","index":1,"value":[.4,.3,.4,1]},
            {"resource":"hair","index":1,"value":[1,.1,0]},
            {"resource":"object","index":0,"value":[.1,0,0]}])
        third=merge(self.base,["same","color","hair","object"],z,"f")
        state=self.delta.run(third)
        extraction=self.delta.extract(self.base,["same","color","hair","object"],self.model.path(third),third["model_sha256"])
        self.assertTrue(extraction["known_projection_verified"])
        self.assertFalse(extraction["raw_blend_accepted"])
        with self.assertRaisesRegex(ValueError,"OUTSIDE_SCOPE"):
            self.delta.extract(self.base,["color"],self.model.path(third),third["model_sha256"])
        self.assertAlmostEqual(state["same"]["values"]["0"][1][2],.35,places=6)
        self.assertAlmostEqual(state["color"]["values"]["1"][0],.4,places=6)
        self.assertAlmostEqual(state["hair"]["values"]["1"][1],.1,places=6)
        self.assertAlmostEqual(state["object"]["values"]["0"][0],.1,places=6)

if __name__=="__main__": unittest.main(verbosity=2)
