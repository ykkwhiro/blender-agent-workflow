"""Runs the public CLI. All files are synthetic and deleted on exit."""
from pathlib import Path
import sys, subprocess, json, tempfile, copy
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
count=0

def run(cmd,t="",actor="controller",payload=None,fail=None,path=None,*extra):
    global count
    args=[sys.executable,"-m","studio",cmd,str(path or project),"--actor",actor,"--ticket",t,
          "--input","-",*extra]
    r=subprocess.run(args,input=json.dumps(payload or {}),capture_output=True,text=True,cwd=ROOT)
    count+=1
    if fail:
        assert r.returncode==2 and fail in r.stderr,(cmd,r.stdout,r.stderr,fail)
    else:
        assert not r.returncode,(cmd,r.stderr)
        return json.loads(r.stdout)

def ticket(t,problem):
    return run("discover",t,"inspection",dict(problem=problem,area="rim",condition="front",
                                             priority=1,reference="goal"))

def decide(t,verdict="different",target=None):
    snap=run("screen")["snapshot"]
    return run("adjudicate",t,"screening",dict(snapshot=snap,verdict=verdict,
                                                target=target,reason="sample"))

def research(t):
    assert run("inbox",actor="research")["id"]==t
    return run("ready",t,"research",dict(reference="goal",method="narrow adjustment"))["owner"]

with tempfile.TemporaryDirectory() as work:
    project=Path(work)/"empty"
    run("bootstrap")
    run("init",fail="COMPLETE_PROJECT_FIRST")
    assert not (project/"state.sqlite").exists()
    project=Path(work)/"synthetic"
    run("bootstrap","","controller",None,None,None,"--demo")
    base=run("init")
    run("init",fail="ALREADY_INITIALIZED")
    a,b="EDIT-01","EDIT-02"
    ticket(a,"width")
    stale=run("screen")["snapshot"]
    ticket(b,"depth")
    run("adjudicate",a,"screening",dict(snapshot=stale,verdict="different",
        target=None,reason="sample"),"STALE_COMPARISON")
    decide(a)
    assert ticket("EDIT-03"," WIDTH ")["state"]=="duplicate"
    assert decide(b,"uncertain",a)["match"]=="suspected_duplicate"
    w,z=research(a),research(b)
    assert (w,z)==("worker1","worker2")
    first=run("reserve",a,w,dict(scope=["width"]))
    assert run("reserve",b,z,dict(scope=["depth"]))["state"]=="waiting"
    run("extend",a,w,dict(scope=["tone"],grant=first["grant"]))
    co=run("checkout",a,w)
    assert co["scope"]==["tone","width"] and co["criteria"][0]["recover"]=="target_shape"
    edit=dict(base=co["base"],grant=co["grant"],patch=dict(width=.84))
    run("check",a,w,edit|dict(grant=first["grant"]), "STALE_GRANT")
    run("check",a,w,edit|dict(patch=dict(depth=.5)), "OUTSIDE_SCOPE")
    run("check",a,w,edit|dict(patch=dict(width=2)), "BOUNDS")
    assert run("check",a,w,edit)["valid"]
    run("submit",a,w,edit)
    run("stage",a,w,dict(reviewer=w),"INDEPENDENT")
    stage=run("stage",a,w,dict(reviewer="judge"))
    blind=Path(stage["blind"])
    rec=run("inspect","","judge",None,None,blind,"--expect",stage["index"])["template"]
    # Synthetic oracle for gate tests only. A real judge sees only the blind bundle.
    candidate=next(k for k in "AB" if Image.open(blind/(k+"-v0-look.png")).tobytes()!=
                   Image.open(project/base["gallery"]/"v0-look.png").tobytes())
    for axis in rec["features"][0]:
        rec["features"][0][axis]=dict(pick=candidate if axis=="target_shape" else "tie",
                                       reason="synthetic evaluation")
    vote=dict(stage=stage["stage"],record=rec)
    run("observe",a,w,vote,"WRONG_REVIEWER")
    assert run("observe",a,"judge",vote)["key"]["candidate"]==candidate
    run("observe",a,"judge",vote,"OBSERVATION_LOCKED")
    assess=[{k:dict(current="equal",best="equal",reason="preserved") for k in rec["features"][0]}]
    decision=dict(stage=stage["stage"],verdict="approve",reason="visible",assessment=assess)
    run("decide",a,"judge",decision,"HOLD_PRIMARY_RECOVERY")
    assess[0]["target_shape"].update(current="better",best="worse")
    assess[0]["neighbor_shape"]["current"]="worse"
    run("decide",a,"judge",decision,"HOLD_CURRENT_neighbor_shape")
    assess[0]["neighbor_shape"]["current"]="equal"
    run("decide",a,"judge",decision)
    img=blind/"B-v1-shape.png"
    old=img.read_bytes()
    img.write_bytes(old+b"tamper")
    merge=dict(stage=stage["stage"])
    run("merge",a,"controller",merge,"EVIDENCE_CHANGED")
    assert run("status")["tip"]==base["tip"]
    img.write_bytes(old)
    assert run("merge",a,"controller",merge)["state"]=="merged"
    co=run("checkout",b,z)
    assert co["base"]!=base["tip"] and co["model"]["width"]==.84
    assert ticket("EDIT-04","width")["match"]=="recurrence"
    assert run("hold",b,z,dict(reason="needs research"))["state"]=="held"
    assert run("reopen",b)["state"]=="research_wait"
    assert run("render")["tip"]==co["base"]
    assert run("history")[-1][1]=="render"
    print("PASS",count,"CLI calls: initialization, screening, reservation, evidence, merge, resume, render")
