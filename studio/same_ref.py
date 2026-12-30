"""Authenticated same-ref configuration changes for previously screened work.

The public transition nonce identifies a transform, never its authorization.
A local immutable seal is issued after the authorized migration's exact ref,
first parent, config pair, plan, board and owner comment readback agree.
"""
import os
import json
import re
from tempfile import NamedTemporaryFile

from .api import data, need, sha, unique
from .issue_store import decode

FIELD="same_ref_screen_v1"
KINDS={"additive-v1","capacity-v1","block-v1","dynamic-v1","geometry-v1","hair-upgrade-v1"}
REV=re.compile("[0-9a-f]{40}")
HASH=re.compile("[0-9a-f]{64}")


def owners(p,issues,seq):
    from .durable import owner_receipt_key
    keys=[]
    for n,issue in issues.items():
        for c in issue["notes"]:
            body=c["body"]
            if (c["user"]["login"]!=p.owner or not body.startswith(p.record_marker)
                    or body.startswith(p.record_marker+"\nWorkflow display v4 ")):continue
            row=decode(body,p)
            need(row["issue"]==n and type(row["seq"]) is int,"SAME_REF_OWNER")
            if row["seq"]<=seq:keys.append(owner_receipt_key(n,c))
    need(len(keys)==len({k[3] for k in keys}),"SAME_REF_DUPLICATE_RECEIPT")
    return sha(data(sorted(keys)))


def bind(old,new,rev,before,after,issues,kind):
    if not old.workflow:return
    need(kind in KINDS and new.workflow and old.identity!=new.identity
         and old.repository==new.repository and old.state_ref==new.state_ref
         and old.model["root"]==new.model["root"] and REV.fullmatch(rev),"SAME_REF_CONFIG")
    after[FIELD]=dict(kind=kind,ref=sha(data([new.repository,new.state_ref])),
        parent=rev,seq=before["seq"]+1,source=old.identity,target=new.identity,
        old_config=sha(data(old.cfg)),new_config=sha(data(new.cfg)),
        before=sha(data(before)),owners=owners(old,issues,before["seq"]))


def directory(p,write=False):
    from pathlib import Path
    root=Path(p.model["root"])/"same-ref-screen-v1"
    if write:root.mkdir(mode=0o700,exist_ok=True)
    need(root.is_dir() and root.resolve()==root and root.stat().st_uid==os.getuid()
         and not root.stat().st_mode & 0o077,"SAME_REF_DIRECTORY")
    return root


def preflight(project,after):
    if FIELD not in after:return
    folder=directory(project,write=True)
    key=sha(data(after[FIELD]))
    need(not any(folder.glob(key+"-*")),"SAME_REF_ALREADY_SEALED")
    # Fail a known storage problem before issuing the remote CAS.
    with NamedTemporaryFile(dir=folder) as f:
        f.write(data(after[FIELD]));f.flush();os.fsync(f.fileno())
        test=f.name+".link"
        os.link(f.name,test)
        os.unlink(test)


def check_transform(rev,before,after,entry):
    need(before["version"]==after["version"]==3 and before["active"]=={}
         and before["project"]==entry["source"]!=entry["target"]
         and rev==entry["parent"] and entry["before"]==sha(data(before))
         and entry["seq"]==before["seq"]+1 and entry["kind"] in KINDS,"SAME_REF_PARENT")
    transition=sha(data([entry["kind"],rev,entry["target"],before["seq"]]))[:32]
    expected=dict(before,project=entry["target"],seq=entry["seq"],transition=transition)
    expected[FIELD]=entry
    # These validators may re-pin a geometry guard on the unchanged basis.
    if entry["kind"] not in ("capacity-v1","geometry-v1") and "protected" in after:
        expected["protected"]=after["protected"]
    need(data(expected)==data(after),"SAME_REF_TRANSFORM")


def seal(old,new,writer,snapshot,tip,observed,plan,expected):
    if not old.workflow:return
    parent,before,issues=snapshot
    rev,after,readback=observed
    entry=after[FIELD]
    # Re-run the registered pair rule; a caller-provided kind/validator
    # cannot turn an arbitrary identity change into a registered one.
    from . import (additive_migration,block_migration,capacity_migration,
                   dynamic_migration,geometry_migration,hair_upgrade_migration)
    validators={"additive-v1":additive_migration,"block-v1":block_migration,
                "capacity-v1":capacity_migration,"dynamic-v1":dynamic_migration,
                "geometry-v1":geometry_migration,"hair-upgrade-v1":hair_upgrade_migration}
    need(entry["kind"] in validators,"SAME_REF_KIND")
    validators[entry["kind"]].validate_pair(old,new)
    if "geometry_v1" in old.model and entry["kind"]!="capacity-v1":
        need(after.get("protected")==new.model["geometry_v1"]["protected"],"SAME_REF_GUARD")
    else:
        need(after.get("protected")==before.get("protected"),"SAME_REF_GUARD")
    need(writer.project.cfg==new.cfg and tip==rev and REV.fullmatch(rev)
         and entry["old_config"]==sha(data(old.cfg)) and entry["new_config"]==sha(data(new.cfg))
         and old.identity==entry["source"] and new.identity==entry["target"]
         and entry["old_config"]==plan["source_config"] and entry["new_config"]==plan["target_config"]
         and entry["source"]==plan["source_identity"] and entry["target"]==plan["target_identity"]
         and plan["board_sha256"]==sha(data(after)) and plan["expected_ref"]==parent
         and plan["plan_sha256"]==expected==sha(data({k:v for k,v in plan.items() if k!="plan_sha256"}))
         and data(issues)==data(readback) and entry["owners"]==owners(new,readback,before["seq"]),
         "SAME_REF_READBACK")
    rebuilt={}
    bind(old,new,parent,before,rebuilt,issues,entry["kind"])
    need(data(rebuilt[FIELD])==data(entry),"SAME_REF_DESCRIPTOR")
    check_transform(parent,before,after,entry)
    chain=iter(writer.state_history(tip))
    head=next(chain,None);prior=next(chain,None)
    need(data(head)==data([rev,after,parent]) and prior and prior[0]==parent and data(prior[1])==data(before),
         "SAME_REF_FIRST_PARENT")
    folder=directory(new,write=True)
    raw=data([entry,rev,sha(data(after)),expected])
    path=folder/(sha(data(entry))+"-"+sha(raw))
    with NamedTemporaryFile(dir=folder) as f:
        f.write(raw);f.flush();os.fsync(f.fileno())
        os.link(f.name,path)
        fd=os.open(folder,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)


def proof(project,entry):
    folder=directory(project)
    files=list(folder.glob(sha(data(entry))+"-*"))
    need(len(files)==1,"SAME_REF_SEAL_REQUIRED")
    path=files[0]
    need(path.resolve()==path and path.is_file() and path.stat().st_uid==os.getuid()
         and not path.stat().st_mode & 0o077,"SAME_REF_SEAL_PATH")
    raw=path.read_bytes()
    evidence=json.loads(raw,object_pairs_hook=unique)
    need(raw==data(evidence),"SAME_REF_SEAL_ENCODING")
    saved,rev,board_hash,approved=evidence
    need(path.name==sha(data(entry))+"-"+sha(data(evidence)) and data(saved)==data(entry)
         and REV.fullmatch(rev) and HASH.fullmatch(board_hash) and HASH.fullmatch(approved)
         and entry["ref"]==sha(data([project.repository,project.state_ref])),"SAME_REF_SEAL")
    return rev,board_hash


def current(project,rev,board,issues):
    if FIELD not in board:return
    entry=board[FIELD]
    tip,digest=proof(project,entry)
    need(entry["target"]==board["project"]==project.identity and board["seq"]>=entry["seq"]
         and entry["owners"]==owners(project,issues,entry["seq"]-1),"SAME_REF_EVIDENCE")
    if board["seq"]==entry["seq"]:
        need(tip==rev and digest==sha(data(board)),"SAME_REF_TIP")


def edge(project,rev,before,next_rev,after,*,screen=False):
    if before.get("project")==after.get("project"):
        need(before.get(FIELD)==after.get(FIELD),"SAME_REF_LINEAGE_CHANGED")
        return
    # Untagged ancestors before rollout remain part of legacy history
    # auditing but can never be crossed to authorize screen reuse.
    if not screen and FIELD not in before and FIELD not in after:return
    if not screen and FIELD not in after:
        # A combined whole-model promotion is a different trust boundary.
        # It can retire the old marker for auditing, never for screen reuse.
        body=after["pending"]["body"]
        row=decode(body,project)
        n=row["issue"];record=row["dependency_transition"]
        need(before["version"]==after["version"]==3 and row["state"]=="reviewed"
             and row["role"]=="review" and row["event"]=="finish" and row["verdict"]=="pass"
             and row["scope"]==["whole_blend"] and row["seq"]==after["seq"]==before["seq"]+1
             and record["source_identity"]==before["project"] and record["target_identity"]==after["project"]
             and record["expected_ref"]==rev and HASH.fullmatch(record["plan_sha256"])
             and row["basis"]==before["basis"] and row["candidate"]==after["basis"]
             and before["active"]=={row["job"]:dict(issue=n,job=row["job"])} and after["active"]=={}
             and after["pending"]["issue"]==n and after["heads"]==before["heads"]|{n:sha(body.encode())},
             "SAME_REF_WHOLE_BOUNDARY")
        proof(project,before[FIELD])
        return
    if not screen and FIELD in after and after[FIELD]["seq"]<after["seq"]:
        # A compensating whole-model rollback can restore the source
        # marker. Never treat that rollback as a pure settings transition.
        row=decode(after["pending"]["body"],project)
        entry=before["basis_review_v1"]
        n=entry["issue"]
        need(row["event"]=="promotion_quarantine" and row["state"]=="held"
             and row["issue"]==n and row["quarantine"]["revision"]==rev
             and row["quarantine"]["receipt"]==entry["receipt"]==before["heads"][n]
             and row["seq"]==after["seq"]==before["seq"]+1
             and after["basis"]==entry["previous"] and after[FIELD]["target"]==after["project"]
             and after["heads"]==before["heads"]|{n:sha(after["pending"]["body"].encode())},
             "SAME_REF_ROLLBACK")
        proof(project,after[FIELD])
        return
    need(FIELD in after,"SAME_REF_UNPROVEN")
    entry=after[FIELD]
    check_transform(rev,before,after,entry)
    need(proof(project,entry)==(next_rev,sha(data(after))),"SAME_REF_COMMIT")
