"""Dependency proofs carried by a plan, independent of job and grant lifetime."""
from .api import data, need, sha
from . import research_guard as guard, screen_retry, ticket_links
from .issue_refs import extract, AmbiguousIssueReference


def unparsed_rows(q,n):
    """Reproduce the original all-ticket receipt when no graph was available."""
    rows={}
    for k in guard.visible(q):
        d=q.info[k]; row=q.rows.get(k,{})
        fields=() if k==n else guard.SEMANTIC+("state","screen_target_signature")
        rows[k]=sha(data([d["source"],d["blocked"],{f:row.get(f) for f in fields}]))
    return rows


def observe(q,r,comp=None):
    n=r["issue"]
    cohort=r.get("comparison_issues")
    if comp is None:comp=q.research(n,cohort)[2]
    try:
        rows,edges=guard.snapshot(q,n,cohort,comp,execution=True)
        return {k:sha(data(v)) for k,v in rows.items()},edges
    except (ValueError,TypeError,KeyError,AttributeError):
        # No graph can prove independence. Bind every source and meaningful
        # dependent record, excluding only the subject's own job transitions.
        return unparsed_rows(q,n),None


def claim(q,r):
    # The specialist may cite another input at finish. Its fingerprint must
    # come from the authenticated claim, never from the submitter or a later
    # observation. Bound the receipt and use a digest for oversized graphs.
    rows,edges=observe(q,r)
    g=r.get("research_guard") or {}
    if g.get("version")==guard.COMPACT_VERSION:
        # Ordinary replies keep the all-row comparison. A separate, bounded
        # claim snapshot is usable only with a complete materials declaration.
        proof={"strict":sha(data(rows))}
        ids=g["dependencies"]
        if (edges is not None and set(ids)<=rows.keys()
                and guard.closure(g["roots"],edges)==set(ids)):
            subset=dict(entries={k:rows[k] for k in ids},
                        edges={k:sorted(edges[k],key=int) for k in ids if edges[k]})
            if len(data(subset))<=18000:
                proof["subset"]=subset
        return proof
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
    roots=({n,*g["materials"]["required"]} if guard.scoped(x)
           else {n,*g.get("roots",[]),*g.get("dependencies",[])})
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


def material_view(q,r,comp):
    return guard.display(q,guard.presented(q,r["issue"],comp))


def exact(q,r,rows,expected):
    # A label that used to prevent parsing can now yield a graph. The old
    # full-set digest still has to match, including every unrelated ticket.
    # Never convert a legacy strict receipt into a linked plan.
    result=fingerprint(rows,None,None)
    if result["hash"]==expected:return result
    original=fingerprint(unparsed_rows(q,r["issue"]),None,None)
    return original if original["hash"]==expected else None


def prepare(q,r,x,*,comp=None):
    initial=r.get("research_inputs")
    if not initial:return None
    scoped=guard.scoped(x)
    if scoped and (r.get("research_guard") or {}).get("version")==guard.COMPACT_VERSION:
        initial=initial.get("subset")
        if not initial:return None
    if scoped and ("strict" in initial or not guard.attested(q,r,x)):return None
    if comp is None:comp=q.research(r["issue"],r.get("comparison_issues"))[2]
    rows,edges=observe(q,r,comp)
    try:
        roots=collect(q,r,x)
    except AmbiguousIssueReference:
        roots=None
    if scoped and roots is None:return None
    if "strict" in initial:
        return exact(q,r,rows,initial["strict"])
    if edges is None:return None
    if not scoped:
        shown=initial["shown"]
        if initial["titles"]!=titles(q,shown):return None
    current=fingerprint(rows,edges,roots)
    if not current:
        if scoped:return None
        return fingerprint(rows,edges,None) if initial["entries"]==rows else None
    graph={k:initial["edges"].get(k,[]) for k in initial["entries"]}
    if current!=fingerprint(initial["entries"],graph,roots):return None
    if scoped:
        a=x["research_dependency_attestation"]
        if set(a["title_only_issues"])&set(current["ids"]):return None
        return dict(current,display=material_view(q,r,comp))
    return dict(current,shown=shown,titles=initial["titles"])


def accepted(q,r):
    info = q.info[r["issue"]]
    required = "ticket" in info or r.get("ticket_study") or q.project.cfg.get("research_intake_v1")
    return not required or bool(ticket_links.acceptance(info,r.get("plan")))


def current(q,r):
    """Single guard for dispatch, launcher, CAS readback and publication."""
    from . import direct_worker
    try:
        if (r.get("state")=="ready" or r.get("role") in ("worker","review")) and not accepted(q,r):
            return False
        if direct_worker.planning(r) or r.get("planning_basis"):
            return (r["source"]==q.info[r["issue"]]["source"]
                    and not q.info[r["issue"]]["blocked"] and direct_worker.start_valid(q,r))
        if r.get("role") not in ("worker","review") and r.get("state")!="ready":
            return True
        n=r["issue"]
        if r["source"]!=q.info[n]["source"] or q.info[n]["blocked"]:return False
        if r.get("ticket_study"):
            if not r.get("researcher") or r["plan_inputs"].get("mode")!="declared_v1":return False
        elif q.project.workflow and not screen_retry.usable(q,n,r):return False
        proof=r["plan_inputs"]
        from . import research_evidence
        if proof.get("mode") == research_evidence.MODE:
            return research_evidence.current(q, r, proof)
        comp=q.research(n,r.get("comparison_issues"))[2]
        rows,edges=observe(q,r,comp)
        actual=(exact(q,r,rows,proof["hash"]) if proof.get("mode")=="strict"
                else fingerprint(rows,edges,proof.get("roots")))
        if actual and "display" in proof:
            actual.update(display=material_view(q,r,comp))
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
            from . import research_evidence
            if research_evidence.active(row):
                need(research_evidence.valid_start(post, row), "LEDGER_PLAN_DRIFT")
                return row["research_inputs"]["required"]
            need(current(post,row),"LEDGER_PLAN_DRIFT")
            return (row.get("plan_inputs") or {}).get("ids",[])
    return []
