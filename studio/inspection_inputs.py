"""Host registration of additional inspection inputs on an existing basis."""
from datetime import UTC, datetime
from pathlib import Path
import re
import secrets

from .api import data, digest, need, sha

DIRECTORY = "inspection-inputs-v1"
FIELDS = {"inputs", "inputs_sha256"}


def manifest(x):
    need(type(x) is dict and set(x)=={"version","assets","conditions"}, "INSPECTION_INPUT_FIELDS")
    version,assets,conditions=x["version"],x["assets"],x["conditions"]
    need(type(version) is str and re.fullmatch("[A-Za-z0-9_.-]{1,64}",version),
         "INSPECTION_INPUT_VERSION")
    need(type(conditions) is str and len(conditions)<=4096 and conditions==conditions.strip()
         and "\0" not in conditions, "INSPECTION_CONDITIONS")
    need(type(assets) is list and len(assets)<=64 and (assets or conditions), "INSPECTION_INPUT_EMPTY")
    pairs={}
    paths=set()
    for a in assets:
        need(type(a) is dict and set(a)=={"kind","path","sha256"}
             and a["kind"] in ("reference","motion","condition")
             and type(a["sha256"]) is str and re.fullmatch("[a-f0-9]{64}",a["sha256"]),
             "INSPECTION_ASSET")
        path=a["path"]
        need(type(path) is str and 0<len(path)<=256 and path==path.strip()
             and not Path(path).is_absolute() and str(Path(path))==path
             and all(part not in ("",".","..") for part in path.split("/"))
             and "\\" not in path and ":" not in path and path.isprintable(),"INSPECTION_ASSET_PATH")
        key=a["kind"],a["sha256"]
        need(key not in pairs and path not in paths,"INSPECTION_DUPLICATE_ASSET")
        paths.add(path)
        pairs[key]=a
    # Local filenames and enumeration order do not change inspection identity.
    ordered=sorted(pairs)
    return dict(x,assets=[pairs[k] for k in ordered]),sha(data([version,conditions,ordered]))


def event_id(basis,perspective,fingerprint):
    return sha(data(["inspection-inputs-v1",basis,perspective,fingerprint]))


def record_key(row):
    if not FIELDS.intersection(row):
        from .inspection_flow import event_key
        return event_key(row["basis"],row["perspective"])
    inputs,h=manifest(row["inputs"])
    need(inputs==row["inputs"] and h==row["inputs_sha256"],"INSPECTION_INPUT_DIGEST")
    return event_id(row["basis"],row["perspective"],h)


def verify_files(q,row):
    if "inputs" not in row:return
    root=Path(q.project.model["root"])/DIRECTORY
    for a in row["inputs"]["assets"]:
        p=root/a["path"]
        try:
            need(p.resolve()==p and p.is_file() and digest(p)==a["sha256"],"INSPECTION_INPUT_CHANGED")
        except (OSError,RuntimeError,ValueError) as exc:
            raise ValueError("INSPECTION_INPUT_CHANGED") from exc


def selected(board):
    return {k:v for k,v in board.get("inspection_events",{}).items() if FIELDS.intersection(v)}


def edge(project,before,after):
    """Only a dedicated single-event CAS can introduce a versioned manifest."""
    old,new=selected(before),selected(after)
    for key,row in old.items():
        need(key in new and all(row[f]==new[key][f] for f in
             ("inputs","inputs_sha256","event","perspective","role","issue","basis")),
             "INSPECTION_INPUT_REWRITE")
        if row["state"]=="complete":
            need(new[key]==row,"INSPECTION_INPUT_COMPLETED")
    added=new.keys()-old.keys()
    if not added:return False
    need(len(added)==1,"INSPECTION_INPUT_BATCH")
    key,=added
    r=new[key]
    need(before["version"] in (3,4) and key not in before["inspection_events"]
         and r["basis"]==before["basis"] and r["perspective"] in project.workflow["perspectives"]
         and key==record_key(r) and datetime.fromisoformat(r["at"]).tzinfo
         and re.fullmatch("[0-9a-f]{32}",after["transition"]),"INSPECTION_INPUT_ORIGIN")
    expected=dict(event=key,basis=before["basis"],perspective=r["perspective"],state="waiting",
                  role="inspection",issue="inspection:"+key,findings=[],at=r["at"],
                  inputs=r["inputs"],inputs_sha256=r["inputs_sha256"])
    board=dict(before,seq=before["seq"]+1,transition=after["transition"],
               inspection_events=before["inspection_events"]|{key:expected})
    need(data(board)==data(after),"INSPECTION_INPUT_MIXED_WRITE")
    return True


def register(q,x):
    from . import durable
    need(q.project.workflow and not q.research_only and q.board["version"] in (3,4),
         "INSPECTION_WORKFLOW_REQUIRED")
    need(set(x)=={"basis","perspective","inputs"} and x["perspective"] in q.project.workflow["perspectives"],
         "INSPECTION_REQUEST")
    need(data(x["basis"])==data(q.basis),"INSPECTION_BASIS_CHANGED")
    inputs,h=manifest(x["inputs"])
    key=event_id(q.basis,x["perspective"],h)
    q.store.authorize()
    if q.rev is None:
        from .receipt_repair import canonical_root
        canonical_root(q,q.board)
        q.model.verify_source(q.store.api,q.basis)
        verify_files(q,dict(inputs=inputs))
        q.rev=q.store.commit(None,q.board)
        rev,root=q.store.board()
        need(rev==q.rev and data(root)==data(q.board),"INSPECTION_ROOT_READBACK")
    durable.verify_migration_history(q.store,(q.rev,q.board,q.issues),drained=False)
    reply=dict(event=key,inputs_sha256=h,launch=False,run=False)
    if key in q.inspections:
        row=q.inspections[key]
        return reply|dict(replayed=True,seq=q.board["seq"],state=row["state"])
    row=dict(event=key,basis=q.basis.copy(),perspective=x["perspective"],state="waiting",
             role="inspection",issue="inspection:"+key,findings=[],at=datetime.now(UTC).isoformat(),
             inputs=inputs,inputs_sha256=h)
    q.model.verify_source(q.store.api,q.basis)
    verify_files(q,row)
    board=dict(q.board,seq=q.board["seq"]+1,transition=secrets.token_hex(16),
               inspection_events=q.inspections|{key:row})
    edge(q.project,q.board,board)
    q._published_rev=q.store.commit(q.rev,board)
    q.board=board
    return reply|dict(replayed=False,seq=board["seq"],state="waiting")
