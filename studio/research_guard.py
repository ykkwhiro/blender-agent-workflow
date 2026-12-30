"""Conservative, authenticated post-screen research comparison guard.

Screening and legacy research still require the complete comparison hash.
Only a proven, unrelated screen-to-duplicate transition may change that
hash for scoped research. Title-only disclosure never drops actual links. No model, reservation or screen rules.
"""
import re
from .api import data, sha
from .issue_refs import extract, AmbiguousIssueReference

VERSION=3
COMPACT_VERSION=4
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


def display(q,shown):
    # This is exactly the ordered title view, plus eligibility. Do not
    # infer that an actor read the underlying evidence from seeing a title.
    return sha(data([[k,q.info[k]["title"],q.info[k]["blocked"]] for k in shown]))


def documents(q,cohort):
    return sha(data([[k,*issue_inputs(q,k)[:2]] for k in cohort]))


def cohort_state(rows,cohort):
    return sha(data([[k,rows[k]["blocked"],rows[k]["state"]] for k in cohort]))


def capture(q,r,comp):
    if not q.project.workflow or r["role"]!="research" or not r.get("screen_actor") or r.get("match") not in ("new","recurrence"):
        return None
    n=r["issue"];cohort=r.get("comparison_issues")
    if not isinstance(cohort,list):return None
    try:
        rows,edges=snapshot(q,n,cohort,comp)
        shown=presented(q,n,comp)
        required={n,*planning_links(q,r,known=visible(q))}
    except (KeyError,TypeError,ValueError,AttributeError):return None
    target=number(q.project,r.get("related"))
    if target:required.add(target)
    roots=required|set(shown)
    deps=closure(roots,edges)
    # Store individual receipts only for visible, resolved dependencies.
    ids=set(cohort)|deps|{n}
    if len(deps)>MAX_ENTRIES or not deps<=rows.keys():return None
    common=dict(comparison=r["comparison"],presented=shown,roots=sorted(roots,key=int),
                dependencies=sorted(deps,key=int))
    # Keep the historical V3 contract available. A new actor may explicitly
    # distinguish ranked titles from evidence, never the reverse. Freeze the
    # minimum dependency set, independent of the actor's later declaration.
    required=closure(required,edges)
    materials=dict(required=sorted(required,key=int),display=display(q,shown),
                   documents=documents(q,cohort))
    if len(ids)<=MAX_ENTRIES:
        body=dict(common,version=VERSION,cohort=cohort,
                  entries={k:rows.get(k) for k in sorted(ids,key=int)})
        if len(data(body))<=MAX_BYTES:
            counts={k:len(issue_inputs(q,k)[2]) for k in cohort
                    if q.rows.get(k,{}).get("screen_source")==q.info[k]["source"]}
            extended=dict(body,materials=dict(materials,counts=counts))
            return extended if len(data(extended))<=MAX_BYTES else body

    # Large cohorts: retain detail only for the complete set of permitted
    # evidence. Pin the rest collectively. No individual historical source
    # proof exists for relaxing a duplicate transition in this format.
    compact=dict(common,version=COMPACT_VERSION,materials=materials,
                 cohort_sha256=sha(data(cohort)),states=cohort_state(rows,cohort),
                 sources=sha(data([rows[k]["source"] for k in cohort])),
                 entries={k:rows[k] for k in common["dependencies"]})
    # Leave room under the 60k record limit for the execution graph (18k),
    # job metadata and the transition to running.
    size=len(data(compact))
    return compact if size<=MAX_BYTES and size+len(data(r))<=36000 else None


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


def canonical_source(q,g,target,canonical,scoped):
    if canonical.get("screen_source")==q.info[target]["source"]:return True
    # An unrelated, already screened canonical may have received additional
    # owner notes. Prove its exact original source is still present as a
    # prefix. No permission to reuse that ticket's own screen is conferred.
    if not scoped:return False
    count=g["materials"]["counts"].get(target)
    title,body,notes=issue_inputs(q,target)
    return (count is not None and count<len(notes)
            and sha(data([title,body,notes[:count]]))==g["entries"][target]["source"]
            ==canonical.get("screen_source"))


def validate(q,r,comp,*,proof=None):
    """Return (valid, unchanged-or-proven unrelated transitions)."""
    g=r.get("research_guard")
    if not g or g.get("version") in (1,2):return comp["snapshot"]==r["comparison"],[]
    try:
        compact=g["version"]==COMPACT_VERSION
        cohort=r["comparison_issues"]
        if (g["version"] not in (VERSION,COMPACT_VERSION) or g["comparison"]!=r["comparison"]
            or len(data(g))>MAX_BYTES
            or len(g["entries"])>MAX_ENTRIES or r["role"]!="research"
            or not q.project.workflow):return False,[]
        n=r["issue"];rows,edges=snapshot(q,n,cohort,comp)
        deps=set(g["dependencies"])
        if compact:
            if (sha(data(cohort))!=g["cohort_sha256"] or comp["snapshot"]!=g["comparison"]
                or cohort_state(rows,cohort)!=g["states"]
                or (proof is None and sha(data([rows[k]["source"] for k in cohort]))!=g["sources"])):
                return False,[]
        elif g["cohort"]!=cohort:return False,[]
        if (set(g["entries"])!=(deps if compact else set(cohort)|deps|{n})
            or n not in g["roots"] or not set(g["presented"])<=set(g["roots"])
            or len(deps)!=len(g["dependencies"]) or len(set(cohort))!=len(cohort)):
            return False,[]
        if presented(q,n,comp)!=g["presented"]:return False,[]
        if proof is None:
            if closure(g["roots"],edges)!=deps:return False,[]
        else:
            # plan_inputs.prepare has already compared both claim and current
            # transitive closures using the explicitly registered materials.
            deps=set(proof["ids"])
            m=g["materials"]
            if (not set(m["required"])<=deps<=set(g["entries"]) or proof["display"]!=m["display"]
                    or documents(q,cohort)!=m["documents"]):return False,[]
        changes=[]
        for k,old in g["entries"].items():
            new=rows.get(k)
            if old is None or new is None:
                if old!=new:return False,[]
                continue
            if old["blocked"]!=new["blocked"]:return False,[]
            if proof is None and old["source"]!=new["source"]:return False,[]
            if k in deps and old!=new:return False,[]
            if old["state"]!=new["state"]:
                if compact:return False,[]
                if old["source"]!=new["source"] or not verified_unrelated_duplicate(q,k,old,new,deps):return False,[]
                target=new["target"]
                canonical=q.rows.get(target,{})
                if (not g["entries"].get(target) or not canonical.get("screen_actor")
                    or not canonical_source(q,g,target,canonical,proof is not None)
                    or canonical.get("match") not in ("new","recurrence")):return False,[]
                changes.append(k)
        if comp["snapshot"]!=r["comparison"] and not changes:return False,[]
        return True,sorted(changes,key=int)
    except (KeyError,TypeError,ValueError,AttributeError):return False,[]


def contract(r):
    g=r.get("research_guard")
    if not g or g.get("version") not in (VERSION,COMPACT_VERSION):return None
    result={"sha256":sha(data(g)),"comparison":g["comparison"],
            "dependencies":g["dependencies"],"presented":g["presented"],
            "required_on_relaxed_finish":"research_dependency_attestation",
            "attestation_schema":{"sha256":sha(data(g)),"consulted_issues":"List of unique numeric Issue strings including subject and presented; subset of dependencies","complete":True},
            "attestation":"Declare all Issues actually consulted, including those read independently outside the supplied job input. The list must include subject and presented inputs, and be a subset of allowed dependencies. If any other Issue, unknown/foreign ticket or ambiguous reference was consulted, omit the attestation: exact full comparison is required."}
    inputs=r.get("research_inputs") or {}
    if "materials" in g and ("entries" in inputs or "subset" in inputs):
        result["materials"]={
            "required":g["materials"]["required"],
            "schema":{"sha256":result["sha256"],"consulted_issues":"Actual evidence IDs including subject",
                      "title_only_issues":"Presented IDs viewed only as titles","complete":True},
            "instructions":"Use this alternative research_dependency_attestation when evidence is known. "
                "Partition all presented IDs between the two lists. Include required inputs that you read "
                "and all citations as evidence. Never mark required or consulted material as title only. "
                "Use an empty title_only_issues list if all presented inputs were consulted."}
    return result


def scoped(x):
    a=x.get("research_dependency_attestation")
    return isinstance(a,dict) and "title_only_issues" in a


def attested(q,r,x):
    """Opt-in with explicit, complete actor declaration and textual checks."""
    c=contract(r)
    a=x.get("research_dependency_attestation")
    keys={"sha256","consulted_issues","complete"}
    if scoped(x):keys.add("title_only_issues")
    if (not c or not isinstance(a,dict) or set(a)!=keys
        or a["sha256"]!=c["sha256"] or a["complete"] is not True):
        return False
    try:
        ids=a["consulted_issues"]
        if (not isinstance(ids,list) or not all(isinstance(v,str) and re.fullmatch(r"[1-9][0-9]*",v) for v in ids)
            or len(ids)!=len(set(ids))):return False
        consulted=set(ids);mandatory={r["issue"],*c["presented"]}
        if scoped(x):
            titles=a["title_only_issues"]
            if (type(titles) is not list or not all(type(i) is str for i in titles)
                    or len(set(titles))!=len(titles) or not set(titles)<=set(c["presented"])
                    or set(titles)&(consulted|set(c["materials"]["required"]))):return False
            mandatory-=set(titles)
            extra=x.get("consulted_issues",[])
            if type(extra) is not list or not set(extra)<=consulted:return False
        if not mandatory<=consulted<=set(c["dependencies"]) or not consulted<=visible(q):return False
        values=[x.get(name,"") for name in ("reference","method","reason")]
        if not all(isinstance(value,str) for value in values):return False
        refs=extract(q.project,*values,known=visible(q))
        return refs<=consulted
    except (AmbiguousIssueReference,KeyError,TypeError,ValueError):return False
