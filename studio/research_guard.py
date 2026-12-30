"""Conservative, authenticated post-screen research comparison guard.

Screening and legacy research still require the complete comparison hash.
Only a proven, unrelated, source-identical screen-to-duplicate transition
may change that hash for scoped research. No model, reservation or screen rules.
"""
import re
from .api import data, sha
from .issue_refs import extract, AmbiguousIssueReference

VERSION=3
MAX_ENTRIES=192
MAX_BYTES=32000
SEMANTIC=("match","related","screen_source","screening","plan","scope",
          "requested_types","dynamic","prior_plan","prior_basis","reason","retry_reason",
          "verdict","candidate","quality_receipt","evidence","result")


def number(project,ticket):
    if not isinstance(ticket,str) or not ticket.startswith(project.ticket_prefix):return None
    n=ticket[len(project.ticket_prefix):]
    return n if re.fullmatch(r"[1-9][0-9]*",n) else None


def visible(q):
    return set(q.info)-set(q.outbox_hidden)


def issue_inputs(q,n):
    issue=q.issues[n]
    notes=[note["body"] for note in issue["notes"]
           if (note.get("user") or {}).get("login")==q.project.owner
           and not note["body"].startswith(q.project.record_marker)]
    return (issue["title"],issue["body"] or "",notes)


def presented(q,n,comp):
    related=sorted(extract(q.project,*issue_inputs(q,n),known=visible(q)),key=int)
    candidates=[number(q.project,c["id"]) for c in comp["candidates"][:6]]
    return list(dict.fromkeys(k for k in related+candidates if k in q.info and k!=n and k not in q.outbox_hidden))


def snapshot(q,n,cohort,comp,*,execution=False):
    """Hash full source and meaningful dependent records, not transient job IDs."""
    states={number(q.project,c["id"]):c["state"] for c in comp["candidates"]}
    rows={}
    edges={}
    # Execution retains a missing numeric reference as an absent watched
    # node. It cannot act as a bridge connecting otherwise unrelated plans.
    known=None if execution else visible(q)
    for k,d in q.info.items():
        if k in q.outbox_hidden:continue
        row=q.rows.get(k,{})
        if execution and k==n:row={}
        links=extract(q.project,*issue_inputs(q,k),known=known)
        semantic={a:row[a] for a in SEMANTIC if a in row}
        # The subject's claim/start record is expected to change. Its
        # original screen result and source are bound separately below.
        if k==n:
            semantic={a:row[a] for a in ("match","related","screen_source","screening") if a in row}
        # Don't interpret machine-generated actor IDs, hash digests,
        # candidate branch names or geometry resources as textual citations.
        # Their authoritative values still participate in the semantic hash.
        prose=[semantic[k] for k in ("related","plan","prior_plan","reason","retry_reason","evidence","result") if k in semantic]
        screen=semantic.get("screening")
        if isinstance(screen,dict):prose.append(screen.get("reason",""))
        links.update(extract(q.project,*prose,known=known))
        target=number(q.project,row.get("related"))
        if row.get("related") is not None and target is None:
            raise ValueError("UNVERIFIED_RELATED_TICKET")
        if row.get("match") in ("duplicate","recurrence") and target is None:
            raise ValueError("UNVERIFIED_RELATED_TICKET")
        if target:links.add(target)
        edges[k]=links
        state=states.get(k)
        if state is None and k!=n:
            state=("resolved" if d["blocked"]=="closed" or row.get("state")=="reviewed" else
                   "duplicate" if row.get("state")=="duplicate" else
                   "external_hold" if d["blocked"] else "research_wait")
        rows[k]={"source":d["source"],"blocked":d["blocked"],"state":state,
                 "semantic":sha(data(semantic)), "target":target}
    return rows,edges


def closure(roots,edges):
    # Canonical links and explicit Issue references are conservatively
    # treated as related in both directions. Missing referenced IDs remain
    # in the closure so a newly visible dependency invalidates the plan.
    graph={}
    for k,links in edges.items():
        for v in links:
            graph.setdefault(k,set()).add(v)
            if v in edges:graph.setdefault(v,set()).add(k)
    seen=set(roots);pending=list(roots)
    while pending:
        for v in graph.get(pending.pop(),()):
            if v not in seen:seen.add(v);pending.append(v)
    return seen


def planning_links(q,r,*,known=None):
    """The subject's job state is normalized out of the graph. Pin its
    disclosed instructions explicitly in every planning path instead."""
    return extract(q.project,r.get("prior_plan") or "",r.get("retry_reason") or "",
                   (r.get("screening") or {}).get("reason",""),known=known)


def capture(q,r,comp):
    if not q.project.workflow or r["role"]!="research" or not r.get("screen_actor") or r.get("match") not in ("new","recurrence"):
        return None
    n=r["issue"];cohort=r.get("comparison_issues")
    if not isinstance(cohort,list) or len(cohort)>MAX_ENTRIES:return None
    try:
        rows,edges=snapshot(q,n,cohort,comp)
        shown=presented(q,n,comp)
        roots={n,*shown}
        roots.update(planning_links(q,r,known=visible(q)))
    except (KeyError,TypeError,ValueError,AttributeError):return None
    target=number(q.project,r.get("related"))
    if target:roots.add(target)
    deps=closure(roots,edges)
    # Store all fixed candidates for proof of unchanged sources, and all
    # dependencies including absent referenced IDs. No Issue prose stored.
    ids=set(cohort)|deps|{n}
    if len(ids)>MAX_ENTRIES:return None
    values={k:rows.get(k) for k in sorted(ids,key=int)}
    body={"version":VERSION,"comparison":r["comparison"],"cohort":cohort,
          "presented":shown,"roots":sorted(roots,key=int),
          "dependencies":sorted(deps,key=int),"entries":values}
    if len(data(body))>MAX_BYTES:return None
    return body


def verified_unrelated_duplicate(q,k,old,new,deps):
    row=q.rows.get(k,{})
    target=new["target"]
    return (old["state"]=="research_wait" and new["state"]=="duplicate"
            and k not in deps and target is not None and target not in deps
            and target!=k and target in q.info and target not in q.outbox_hidden
            and row.get("role")=="screen" and row.get("event")=="finish"
            and row.get("state")=="duplicate" and row.get("match")=="duplicate"
            and row.get("screen_source")==new["source"] and bool(row.get("screen_actor"))
            and q.rows.get(target,{}).get("state")!="duplicate"
            and not q.info[target]["blocked"])


def validate(q,r,comp):
    """Return (valid, unchanged-or-proven unrelated transitions)."""
    g=r.get("research_guard")
    if not g or g.get("version") in (1,2):return comp["snapshot"]==r["comparison"],[]
    try:
        if (g["version"]!=VERSION or g["comparison"]!=r["comparison"]
            or g["cohort"]!=r["comparison_issues"] or len(data(g))>MAX_BYTES
            or len(g["entries"])>MAX_ENTRIES or r["role"]!="research"
            or not q.project.workflow):return False,[]
        n=r["issue"];rows,edges=snapshot(q,n,g["cohort"],comp)
        deps=set(g["dependencies"])
        if (set(g["entries"])!=set(g["cohort"])|deps|{n}
            or n not in g["roots"] or not set(g["presented"])<=set(g["roots"])
            or len(deps)!=len(g["dependencies"]) or len(set(g["cohort"]))!=len(g["cohort"])):
            return False,[]
        if closure(g["roots"],edges)!=deps or presented(q,n,comp)!=g["presented"]:
            return False,[]
        changes=[]
        for k,old in g["entries"].items():
            new=rows.get(k)
            if old is None or new is None:
                if old!=new:return False,[]
                continue
            if old["source"]!=new["source"] or old["blocked"]!=new["blocked"]:return False,[]
            if k in deps and old!=new:return False,[]
            if old["state"]!=new["state"]:
                if not verified_unrelated_duplicate(q,k,old,new,deps):return False,[]
                target=new["target"]
                canonical=q.rows.get(target,{})
                if (not g["entries"].get(target) or not canonical.get("screen_actor")
                    or canonical.get("screen_source")!=q.info[target]["source"]
                    or canonical.get("match") not in ("new","recurrence")):return False,[]
                changes.append(k)
        if comp["snapshot"]!=r["comparison"] and not changes:return False,[]
        return True,sorted(changes,key=int)
    except (KeyError,TypeError,ValueError,AttributeError):return False,[]


def contract(r):
    g=r.get("research_guard")
    if not g or g.get("version")!=VERSION:return None
    return {"sha256":sha(data(g)),"comparison":g["comparison"],
            "dependencies":g["dependencies"],"presented":g["presented"],
            "required_on_relaxed_finish":"research_dependency_attestation",
            "attestation_schema":{"sha256":sha(data(g)),"consulted_issues":"List of unique numeric Issue strings including subject and presented; subset of dependencies","complete":True},
            "attestation":"Declare all Issues actually consulted, including those read independently outside the supplied job input. The list must include subject and presented inputs, and be a subset of allowed dependencies. If any other Issue, unknown/foreign ticket or ambiguous reference was consulted, omit the attestation: exact full comparison is required."}


def attested(q,r,x):
    """Opt-in with explicit, complete actor declaration and textual checks."""
    c=contract(r)
    a=x.get("research_dependency_attestation")
    if (not c or not isinstance(a,dict) or set(a)!={"sha256","consulted_issues","complete"}
        or a["sha256"]!=c["sha256"] or a["complete"] is not True):
        return False
    try:
        ids=a["consulted_issues"]
        if (not isinstance(ids,list) or not all(isinstance(v,str) and re.fullmatch(r"[1-9][0-9]*",v) for v in ids)
            or len(ids)!=len(set(ids))):return False
        consulted=set(ids);mandatory={r["issue"],*c["presented"]}
        if not mandatory<=consulted<=set(c["dependencies"]) or not consulted<=visible(q):return False
        values=[x.get(name,"") for name in ("reference","method","reason")]
        if not all(isinstance(value,str) for value in values):return False
        refs=extract(q.project,*values,known=visible(q))
        return refs<=consulted
    except (AmbiguousIssueReference,KeyError,TypeError,ValueError):return False
