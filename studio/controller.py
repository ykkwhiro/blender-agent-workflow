"""One trusted local controller. Callers must supply authenticated actor identities."""
from types import SimpleNamespace
from pathlib import Path
import secrets, math, shutil
from PIL import Image
from adapters import ADAPTERS
from . import evidence, gate, screening, intake
from .api import data, jsonfile, need, save, sha

ACTIVE = {"editing","submitted","review","approved"}
HELD = ACTIVE | {"assigned"}


def bootstrap(root, demo):
    root.mkdir(mode=0o700,parents=True,exist_ok=False)
    for name in ("assets","galleries","reviews"):
        (root/name).mkdir()
    src = Path(__file__).resolve().parents[1]/"templates"
    for file in src.iterdir():
        shutil.copyfile(file,root/file.name)
    if demo:
        cfg = dict(project=secrets.token_hex(12),adapter="demo-surface",
                   workers=["worker1","worker2"],
                   views=[dict(label=str(y),yaw=y) for y in (0,-35,35)],
                   parameters={k:dict(low=a,high=b,locks=[tag]) for k,a,b,tag in
                               [("width",.5,1.1,"geometry"),("depth",.45,1,"geometry"),
                                ("tone",120,240,"appearance")]},
                   criteria=[dict(target="width",neighbor="upper edge",view="front and obliques",
                                  reference="goal.png",best="prior.png",recover="target_shape",
                                  reason="original test surface")],private_images=[])
        model = dict(width=.76,depth=.63,tone=185)
        for name,x in (("goal",.89),("prior",.87)):
            ADAPTERS[cfg["adapter"]].render(model | {"width":x},cfg["views"][0],False).save(
                root/"assets"/(name+".png"))
        save(root/"model.json",model)
        save(root/"project.json",cfg)
    return dict(project_path=str(root),demo=demo,initialized=False)


def numbers(cfg, values):
    need(isinstance(values,dict) and values and values.keys()<=cfg["parameters"].keys(),"SCOPE")
    for k,v in values.items():
        spec=cfg["parameters"][k]
        need(type(v) in (int,float) and math.isfinite(v) and spec["low"]<=v<=spec["high"],"BOUNDS")
        need(type(spec["locks"])==list and all(isinstance(x,str) and x for x in spec["locks"]),"LOCKS")


def initialize(root,cfg):
    need(cfg["project"] and cfg["adapter"] in ADAPTERS and cfg["views"] and cfg["workers"],
         "COMPLETE_PROJECT_FIRST")
    need(len(set(cfg["workers"]))==len(cfg["workers"]) and all(cfg["workers"]),"WORKER_IDS")
    model=jsonfile(root/"model.json")
    need(model.keys()==cfg["parameters"].keys(),"PARAMETERS")
    numbers(cfg,model)
    return dict(seq=0,config=sha(data(cfg)),tip=sha(data([cfg,model])),model=model,
                gallery=evidence.gallery(root,cfg,model),assets=evidence.hashes(evidence.assets(root,cfg)),
                rows={})


def locks(cfg, scope):
    return sorted({"param:"+k for k in scope} | {"group:"+x for k in scope
                   for x in cfg["parameters"][k]["locks"]})


def compete(g,cfg):
    rows=g["rows"].values()
    ranked=sorted(rows,key=lambda r:(r["priority"],r["queued"]))
    busy={r["owner"] for r in rows if r["state"] in HELD}
    used={x for r in rows if r["state"] in ACTIVE for x in r["resources"]}
    for r in ranked:
        if r["state"] not in ("ready","waiting"):
            continue
        if any(g["rows"][k]["state"]!="merged" for k in r.get("depends",[])):
            continue
        if r["state"]=="waiting":
            if used.intersection(r["resources"]) or r["owner"] in busy:
                continue
            who=r["owner"]
            used.update(r["resources"])
            r.update(state="editing",base=g["tip"],grant=secrets.token_hex(16))
        else:
            who=next((w for w in cfg["workers"] if w not in busy),None)
            if who is None:
                break
            r.update(state="assigned",owner=who)
        busy.add(who)


def release(r, state):
    for k in ("grant","base","patch","review","owner","resources","scope"):
        r.pop(k,None)
    r.update(state=state,owner=None,scope=[],resources=[])


def operate(root,cfg,g,cmd,actor,t,x):
    rows=g["rows"]
    r=rows.get(t)
    view=SimpleNamespace(rows=rows,seq=g["seq"],legacy=[],tip=g["tip"],
                         ticket_pattern=cfg.get("ticket_pattern",r"EDIT-[A-Za-z0-9_-]{1,60}"),
                         priority_ranks=cfg.get("priority_ranks",(1,2,3)))
    event=dict(ticket=t,actor=actor,cmd=cmd,input=x,screened=True)
    if cmd=="discover":
        need(x.get("area") and x.get("condition"),"AREA_AND_CONDITION")
        intake.ingest(view,event)
        screening.exact(view,rows[t])
    elif cmd=="screen":
        pending=screening.first(view)
        return screening.compare(view,pending) if pending else {}
    elif cmd=="adjudicate":
        screening.adjudicate(view,event)
    elif cmd=="inbox":
        item=screening.next_for(view,actor)
        if not item:
            return {}
        if item["state"]=="research_wait":
            screening.handoff(view,dict(event,ticket=item["id"],cmd="investigate"))
        return item
    elif cmd=="ready":
        need(r and r.get("investigator")==actor and r["state"]=="researching","NOT_RESEARCHER")
        deps=x.pop("depends",[])
        need(isinstance(deps,list) and all(k in rows and k!=t for k in deps),"DEPENDENCY")
        todo=list(deps)
        seen=set()
        while todo:
            k=todo.pop()
            need(k!=t,"DEPENDENCY_CYCLE")
            if k not in seen:
                seen.add(k)
                todo.extend(rows[k].get("depends",[]))
        r["depends"]=deps
        intake.ingest(view,event)
    elif cmd=="reopen":
        need(r and r["state"]=="held","NOT_HELD")
        r.update(state="research_wait",queued=g["seq"])
    elif cmd in ("observe","decide","merge"):
        need(r and r["state"]==("approved" if cmd=="merge" else "review"),"REVIEW_REQUIRED")
        v=r["review"]
        index=evidence.check(root,g,r,cfg,x["stage"])
        c=v["claim"]["comparison"]
        if cmd=="merge":
            need(v["verdict"]=="approve","NOT_APPROVED")
            gate.approve(c,v["record"],v["assessment"],v["key"],index)
            model=g["model"] | r["patch"]
            gallery=evidence.gallery(root,cfg,model)
            need(gallery["rgb"]==v["claim"]["rgb"],"RENDER_CHANGED")
            g.update(model=model,gallery=gallery,tip=sha(data([g["tip"],v["id"],model])))
            release(r,"merged")
        else:
            need(actor==v["reviewer"],"WRONG_REVIEWER")
            if cmd=="observe":
                need("record" not in v,"OBSERVATION_LOCKED")
                gate.observe(c,x["record"])
                v["record"]=x["record"]
                return dict(release=True,key=v["key"])
            verdict=x["verdict"]
            need(verdict in ("approve","hold","reject"),"VERDICT")
            r["reason"]=gate.text(x["reason"])
            if verdict=="approve":
                gate.approve(c,v.get("record"),x["assessment"],v["key"],index)
                v.update(verdict=verdict,assessment=x["assessment"])
                r["state"]="approved"
            else:
                release(r,"held")
    else:
        need(r and actor==r.get("owner"),"NOT_HOLDER")
        if cmd=="hold":
            r["reason"]=gate.text(x["reason"])
            release(r,"held")
        elif cmd in ("reserve","extend"):
            need(r["state"]==("assigned" if cmd=="reserve" else "editing"),"RESERVATION_STATE")
            if cmd=="extend":
                need(x["grant"]==r["grant"],"STALE_GRANT")
            scope=x["scope"]
            need(isinstance(scope,list) and scope and set(scope)<=cfg["parameters"].keys(),"SCOPE")
            scope=sorted(set(scope)|set(r["scope"]))
            # Atomic full-set acquisition prevents two extensions deadlocking.
            r.update(scope=scope,resources=locks(cfg,scope),grant=None,state="waiting")
        elif cmd=="refresh":
            need(r["state"] in ACTIVE and r["base"]!=g["tip"],"NO_REFRESH")
            r.pop("patch",None)
            r.pop("review",None)
            r.update(state="editing",base=g["tip"],grant=secrets.token_hex(16))
        else:
            need(r["state"] in ACTIVE and r["base"]==g["tip"],"REFRESH_REQUIRED")
            if cmd=="checkout":
                need(r["state"]=="editing","NOT_EDITING")
                return dict(ticket=t,base=g["tip"],grant=r["grant"],scope=r["scope"],
                            model=g["model"],criteria=cfg["criteria"],assets=g["assets"])
            if cmd in ("check","submit"):
                need(r["state"]=="editing" and x["base"]==g["tip"] and x["grant"]==r["grant"],
                     "STALE_GRANT")
                need(set(x)=={"base","grant","patch"} and set(x["patch"])<=set(r["scope"]),
                     "OUTSIDE_SCOPE")
                numbers(cfg,x["patch"])
                if cmd=="check":
                    return dict(valid=True)
                r.update(state="submitted",patch=x["patch"])
            elif cmd=="stage":
                need(r["state"]=="submitted","NOT_SUBMITTED")
                reviewer=gate.text(x["reviewer"])
                need(reviewer not in cfg["workers"]+["controller",r["inspector"],r["investigator"]],"INDEPENDENT")
                result=evidence.stage(root,g,r,cfg)
                r["review"]["reviewer"]=reviewer
                r["state"]="review"
                return result
            else:
                raise ValueError("COMMAND")
    compete(g,cfg)
    item=rows[t]
    return {k:item[k] for k in ("id","state","match","owner","scope","base","grant") if k in item}

