"""Derive single-ticket reading requirements from the existing ledger proof."""
from pathlib import PurePosixPath

from . import research_evidence as evidence, durable, ticket_links
from .api import data, need, sha


def owner_notes(issue, project):
    return [c["body"] for c in sorted(issue["notes"], key=lambda c:c["id"])
            if (c.get("user") or {}).get("login")==project.owner
            and not c["body"].startswith(project.record_marker)]


def supplement(q, n):
    # Never concatenate history or guess which older correction was superseded.
    notes = owner_notes(q.issues[n], q.project)
    if not notes:
        return {}
    note = notes[-1].strip()
    need(0 < len(notes[-1]) <= 4096 and note, "SUPPLEMENT_REQUIRED")
    # Keep standing cautions separate from historical measurements and decisions.
    result = {"supplement":note}
    consolidated = ("Effective requirements:", "有効要件：", "有効要件:")
    correction = ("訂正：","訂正:","Correction:")
    cautions = []
    for old in reversed(notes):
        if old.strip().startswith(consolidated):
            break
        for line in reversed(old.splitlines()):
            line = line.strip()
            if line.startswith(correction):
                result.setdefault("correction",line)
            if line.startswith(("注意：","注意:","Caution:","制約：","Constraint:")):
                cautions.append(line)
    if result.get("correction") in note.splitlines():
        del result["correction"]
    if cautions:
        result["cautions"] = list(dict.fromkeys(reversed(cautions)))
    return result


def material_id(path):
    stem = PurePosixPath(path).stem
    return stem if durable.ident(stem) else "asset-"+sha(path.encode())


def requirements(q, row):
    n = row["issue"]
    plan = row.get("plan_inputs") or {}
    study = evidence.active(row) and row["role"]=="research"
    declared = study or plan.get("mode")==evidence.MODE
    need(row["source"]==q.info[n]["source"], "SUBJECT_CHANGED")
    result = dict(issue=n, source=q.info[n]["source"], **supplement(q,n))
    registry = q.sources
    ticket = q.info[n].get("ticket")
    condition = ticket_links.acceptance(q.info[n],row.get("plan"))
    if ticket or condition or (row.get("ticket_study") and not study):
        result["acceptance"] = condition
    if not declared:
        # A legacy comparison is not a proof for a newly registered source.
        scope = (row.get("planning_dependencies") or plan).get("ids", [])
        need(not ticket and not any(registry.get(k,{}).get(key) for k in [n,*scope]
                     for key in ("references","assets")), "DECLARED_PLAN_REQUIRED")
        return result
    hashes, edges = evidence.graph(q, n, roots=[n] if study else plan["roots"])
    if study:
        proof = row["research_inputs"]
        selected = evidence.closure([n], edges)
        need(selected==proof["required"] and all(hashes[k]==proof["catalog"][k] for k in selected),
             "STUDY_CHANGED")
    else:
        proof = plan
        selected = evidence.closure(proof["roots"], edges)
        need(n in selected and selected==proof["ids"]
             and sha(data({k:hashes[k] for k in selected}))==proof["hash"], "PLAN_CHANGED")
    need(len(selected)<=65, "MATERIAL_SCOPE")
    # A ticket-driven role gets only its own subject. The producer still
    # verifies declared dependency receipts and resolves their registered artifacts.
    ticket_only = row.get("ticket_study") is True
    subjects = {}
    files = {}
    for k in selected:
        d = q.info[k]
        names = []
        for asset in (ticket_links.resolve(q,k) or {}).get("assets",[]):
            key = material_id(asset["path"])
            need(key not in files or files[key]==asset, "AMBIGUOUS_MATERIAL_ID")
            files[key] = asset
            names.append(key)
        if ticket_only:
            continue
        subjects[k] = dict(source=d["source"], materials=names)
        if k!=n:
            subjects[k].update(title=d["title"],problem=d["problem"],reference=d["reference"],
                                   **supplement(q,k))
    assignment = sorted(files.values(),key=lambda a:a["path"])
    if study:
        need(assignment==proof["assets"], "STUDY_CHANGED")
    elif any("ticket" in q.info[k] for k in selected):
        need(proof.get("files_sha256")==sha(data(assignment)), "MATERIAL_CHANGED")
    if ticket_only:
        subjects = {n: dict(source=q.info[n]["source"], materials=sorted(files))}
        result["ticket_only"] = True
    result.update(proof_sha256=sha(data(proof)), subjects=subjects,
                  files=files)
    need(len(data(result))<=65536, "MATERIAL_SCOPE")
    return result


def describe(q, row, out):
    # Inability to project must not block failure, release or ledger recovery.
    try:
        fields = requirements(q, row)
    except (ValueError, KeyError, TypeError) as exc:
        fields = {"hold":str(exc) if isinstance(exc,ValueError) else "INCOMPLETE_BINDING"}
    out.update(role_inputs=fields, role_inputs_sha256=sha(data(fields)))
