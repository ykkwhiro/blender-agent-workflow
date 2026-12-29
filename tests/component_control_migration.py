"""Metadata-only connector route and drained state planning under component config."""
import json,sys,copy,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from studio.project import Project,load
from studio.issue_store import initial
from studio.control import plan
from studio.component_migration import prepare
from dispatch_drill import fixture
base=load(); cfg=copy.deepcopy(base.cfg)
cfg["model"].update(strategy="typed_blender_v1",resources={"tint":{"type":"color","data":"M","users":["O"],"attribute":"Tint","indices":[0],"max_change":.1,"groups":["color"]}})
cfg["scopes"]={"tint":["tint"]};cfg["capacity"]["worker"]=2;cfg["total_limit"]=5;cfg["worker_ids"]=["one","two"];cfg["state_ref"]="heads/state/test-components";cfg["v2_compatible"]=False
target=Project(cfg)
issue=fixture(1)
old=initial(base);issues={"1":issue}
migration=prepare(base,target,"a"*40,old,issues)
assert migration["board"]["project"]==target.identity and migration["new_state_ref"]=="heads/state/test-components"
try:prepare(base,target,"a"*40,old|{"active":{"x":{}}},issues)
except ValueError as e:assert "DRAIN" in str(e)
else:raise AssertionError("active migration accepted")
board=migration["board"];rev="b"*40;history=[dict(revision=rev,parent=None,board=copy.deepcopy(board))]
def call(action,x):
    global board,rev
    payload={"action":action,"input":x,"expected_sha":rev,"board":board,"issues":issues,
             "basis_branch":{"name":board["basis"]["branch"],"commit":{"sha":board["basis"]["commit"]}},
             "authorization":{"repository":target.repository,"owner":target.owner,"private":True,"push":True},
             "history":history,"history_sources":{"a"*40:[dict(revision="a"*40,parent=None,board=old)]},
             "source_refs":{base.state_ref:"a"*40}}
    r=plan(target,payload)
    m=r["mutation"]
    if m:
        assert m["ref"]==target.state_ref and m["expected_sha"]==rev and m["force"] is False
        assert m["board"]["basis"]==board["basis"]
        prior=rev;board=m["board"];rev=hashlib.sha1((prior+str(board["seq"])).encode()).hexdigest()
        history.insert(0,dict(revision=rev,parent=prior,board=copy.deepcopy(board)))
        note=issue
        note["comments"]+=1;note["notes"].append({"id":note["comments"],"user":{"login":target.owner},"body":m["comment"]["body"]})
    return r["result"]
a=call("tick",{});assert a["launch"] and a["job"]["role"]=="research" and "operation_types" in a["job"]["finish_fields"]
who={"job":a["job_id"],"thread":"research-fixture"}
assert call("start",who)["run"]
r=call("finish",who|{"comparison":a["job"]["comparison"],"verdict":"different","reason":"test","method":"adjust existing color","reference":"VIEW_A","scope":["tint"],"operation_types":["color"]})
assert r["state"]=="ready"
assert not call("tick",{})["launch"],"metadata-only runner must never launch worker"
print("PASS separate ref migration plan, active migration rejection, metadata-only component discovery/claim/start/typed-ready and worker non-launch")
