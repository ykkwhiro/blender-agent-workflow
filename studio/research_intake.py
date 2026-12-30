"""Single-ticket admission. Existing historical decisions are read-only."""
from . import research_evidence as evidence
from .api import data, need, sha
from . import ticket_links

FLAG = "research_intake_v1"
FIRST = "initial_comparison_v1"
SOURCE = "initial_research_v1"


def initial(row):
    return row.get("role") == "research" and row.get(FIRST) is True


def source(row):
    return isinstance(row.get("screening"),dict) and row["screening"].get("source") == SOURCE


def comparison_material(q, n, keys):
    entries = {k:ticket_links.resolve(q,k) for k in [n,*keys]}
    for value in entries.values():
        if value:
            evidence.check_files(q, value["assets"])
    return sha(data(entries))


def missing(q,row):
    """Check the actual worker projection, including inherited file IDs, before reserving."""
    if not (row.get("ticket_study") or q.project.cfg.get(FLAG)):
        return []
    from launcher.ticket_context import context
    job = q.job(dict(row,role="worker",state="assigned"))
    if "hold" in job["role_inputs"]:
        return [job["role_inputs"]["hold"]]
    packet = context(job)
    return packet.get("fields",[])


def study_inputs(q, n, old):
    probe = dict(issue=n, role="research", job="0"*32, basis=q.basis,
                 ticket_study=True, prior_plan=old.get("plan") or old.get("prior_plan"))
    if old.get("match")=="recurrence":
        probe.update(match="recurrence",related=old["related"])
    return evidence.capture(q,probe,None)


def index(q):
    """Validate the selected ticket before a claim can leave a producer fence."""
    if not q.project.cfg.get(FLAG) or q.legacy:
        return
    options = []
    for opt in q.options:
        n = opt["issue"]
        old = q.rows.get(n,{})
        try:
            if opt["role"]=="inspection":
                event=q.inspections[opt["event"]]
                if event["basis"]!=q.basis or not event.get("inputs",{}).get("conditions"):
                    continue
            elif opt["role"]=="research":
                inputs = study_inputs(q,n,old)
                if (old.get("study") and old["state"]=="discovered" and old.get("event")=="finish"
                        and old["source"]==q.info[n]["source"] and old["basis"]==q.basis
                        and evidence.current(q,old,old["study_inputs"])):
                    opt["task"]="plan"
                from . import hold_retry
                marker = old.get(hold_retry.FIELD)
                if marker:
                    need(hold_retry.qa_current(q,old), "HOLD_QA_REQUIRED")
                    # Only the original study and its distinct planning step.
                    need((old["event"]=="retry" or opt.get("task")=="plan")
                         and marker["inputs"]==sha(data(inputs))
                         and marker["source"]==q.info[n]["source"], "HOLD_RETRY_INPUT_CHANGED")
            elif opt["role"]=="worker":
                # plan_inputs.current already verified the linked files and hashes.
                fields = missing(q,old)
                if fields:
                    q.blocked[n] = ", ".join(fields)
                    continue
        except ValueError as exc:
            q.blocked[n] = str(exc)
            continue
        options.append(opt)
    q.options = options


def by_canonical(q):
    grouped = {}
    for n, row in q.managed.items():
        item = row.get("duplicate_evidence_v1")
        if row.get("state") != "duplicate" or not item:
            continue
        k = item["canonical"]
        state = "closed" if q.info[n]["blocked"]=="closed" else "recorded"
        grouped.setdefault(k, []).append(dict(item, status=state, receipt=q.board["heads"][n]))
    return grouped
