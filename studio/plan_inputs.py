"""Dependency proofs carried by a plan, independent of job and grant lifetime."""
from .api import data, need, sha
from . import research_guard as guard, screen_retry
from .issue_refs import extract, AmbiguousIssueReference


def observe(q,r):
    n=r["issue"]
    cohort=r.get("comparison_issues")
    comp=q.research(n,cohort)[2]
    try:
        rows,edges=guard.snapshot(q,n,cohort,comp,execution=True)
        return {k:sha(data(v)) for k,v in rows.items()},edges
    except (ValueError,TypeError,KeyError,AttributeError):
        # No graph can prove independence. Bind every source and meaningful
        # dependent record, excluding only the subject's own job transitions.
        rows={}
        for k in guard.visible(q):
            d=q.info[k]; row=q.rows.get(k,{})
            fields=() if k==n else guard.SEMANTIC+("state","screen_target_signature")
            rows[k]=sha(data([d["source"],d["blocked"],{f:row.get(f) for f in fields}]))
        return rows,None


def claim(q,r):
    # The specialist may cite another input at finish. Its fingerprint must
    # come from the authenticated claim, never from the submitter or a later
    # observation. Bound the receipt and use a digest for oversized graphs.
    rows,edges=observe(q,r)
    if edges is not None and len(rows)<=guard.MAX_ENTRIES:
        # Freeze reverse links too. A removed edge must not make its former
        # endpoint disappear when the specialist names a late dependency.
        graph={k:sorted(v,key=int) for k,v in edges.items() if v}
        shown=q.job(r).get("compare_issues",{})
        proof=dict(entries=rows,edges=graph,shown=sorted(shown,key=int),
                   titles=titles(q,shown))
        if len(data(proof))<=18000:return proof
    return {"strict":sha(data(rows))}


def collect(q,r,x):
    n=r["issue"]
    g=r.get("research_guard") or {}
    roots={n,*g.get("roots",[]),*g.get("dependencies",[])}
    target=guard.number(q.project,r.get("related"))
    if target:roots.add(target)
    for payload in (x,x.get("research_dependency_attestation",{})):
        need(isinstance(payload,dict),"RESEARCH_DEPENDENCY_DECLARATION")
        ids=payload.get("consulted_issues",[])
        need(type(ids) is list and all(type(i) is str and i in guard.visible(q) for i in ids)
             and len(ids)==len(set(ids)),"RESEARCH_DEPENDENCY_DECLARATION")
        roots.update(ids)
    roots.update(guard.planning_links(q,r))
    roots.update(extract(q.project,r["plan"],x.get("reason","")))
    return sorted(roots,key=int)


def titles(q,shown):
    # Without a scoped contract, ranking exposes titles, not the other
    # jobs' methods or outcomes. Pin the workflow sources as well. Explicit
    # links, declarations and scoped guard roots additionally bind semantics.
    return sha(data({k:([q.info[k]["source"],q.info[k]["blocked"]] if q.project.workflow
                        else q.info[k]["title"]) for k in shown if k in guard.visible(q)}))


def fingerprint(rows,edges,roots):
    if roots is None:
        return {"mode":"strict","hash":sha(data(rows))}
    if edges is None:return None
    ids=sorted(guard.closure(roots,edges),key=int)
    if len(ids)>guard.MAX_ENTRIES:return None
    return {"mode":"linked","roots":roots,"ids":ids,
            "hash":sha(data({k:rows.get(k) for k in ids}))}


def prepare(q,r,x):
    initial=r.get("research_inputs")
    if not initial:return None
    rows,edges=observe(q,r)
    try:
        roots=collect(q,r,x)
    except AmbiguousIssueReference:
        roots=None
    if "strict" in initial:
        return fingerprint(rows,edges,None) if initial["strict"]==sha(data(rows)) else None
    if edges is None:return None
    shown=initial["shown"]
    if initial["titles"]!=titles(q,shown):return None
    current=fingerprint(rows,edges,roots)
    if not current:
        return fingerprint(rows,edges,None) if initial["entries"]==rows else None
    graph={k:initial["edges"].get(k,[]) for k in initial["entries"]}
    if current!=fingerprint(initial["entries"],graph,roots):return None
    return dict(current,shown=shown,titles=initial["titles"])


def current(q,r):
    """Single guard for dispatch, launcher, CAS readback and publication."""
    from . import direct_worker
    try:
        if direct_worker.planning(r) or r.get("planning_basis"):
            return (r["source"]==q.info[r["issue"]]["source"]
                    and not q.info[r["issue"]]["blocked"] and direct_worker.start_valid(q,r))
        if r.get("role") not in ("worker","review") and r.get("state")!="ready":
            return True
        n=r["issue"]
        if r["source"]!=q.info[n]["source"] or q.info[n]["blocked"]:return False
        if q.project.workflow and not screen_retry.usable(q,n,r):return False
        proof=r["plan_inputs"]
        rows,edges=observe(q,r)
        actual=fingerprint(rows,edges,proof.get("roots"))
        if actual and "shown" in proof:
            actual.update(shown=proof["shown"],titles=titles(q,proof["shown"]))
        return bool(proof) and actual==proof
    except (KeyError,ValueError,TypeError,AttributeError):
        return False


def verify_written(post,out):
    # At research finish the prior row still contains a transient comparison
    # guard. Only the newly authenticated head contains the execution proof.
    if (out.get("run") or out.get("grant") or out.get("launch") or out.get("advanced")
            or out.get("quality_pending") or out.get("state") in ("ready","review_wait")):
        row=post.rows.get(out.get("issue")) or post.active_rows.get(out.get("job_id"))
        if row and row.get("role")!="inspection":
            need(current(post,row),"LEDGER_PLAN_DRIFT")
            return (row.get("plan_inputs") or {}).get("ids",[])
    return []
