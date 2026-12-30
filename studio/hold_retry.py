"""A held ticket may open one new, read-only study. No launch authority here."""
from .api import data, sha

MODEL = "gpt-6.3-astra"
FIELD = "astra_retry_v1"


def eligible(q, n):
    from .research_intake import study_inputs
    r = q.managed.get(n)
    if (not q.project.cfg.get(FIELD) or not r or r.get("state")!="held"
            or r.get("released") is not True or FIELD in r or q.info[n]["blocked"]
            or r.get("role") not in ("research","worker","review")
            or r.get("event") not in ("finish","conflict","release","planning_hold")
            or r.get("match") in ("duplicate","suspected_duplicate")
            or n in q.outbox_hidden or n in q.reserved.values()
            or any(a["issue"]==n for a in q.active.values())):
        return None
    # Never classify prose as a clearance. Give the trusted policy the exact
    # stopped record and the current inputs. A review's own finding takes precedence.
    reason = (r.get("inspection") if r["role"]=="review" and r["event"]=="finish" else r.get("reason"))
    if not isinstance(reason,str) or not reason.strip():
        return None
    try:
        inputs = sha(data(study_inputs(q,n,r)))
    except (ValueError,OSError):
        return None
    return dict(project=q.project.identity,issue=n,role=r["role"],job=r["job"],seq=r["seq"],inputs=inputs,
                receipt=q.board["heads"][n],source=q.info[n]["source"],basis=sha(data(q.basis)),
                reason=reason,model=MODEL)


def request(row):
    return row.get(FIELD,{}).get("model")


def ordered(q):
    from studio.scheduler import admit
    studies=[dict(role="research",issue=n) for n,r in q.managed.items()
             if r["state"]=="held" and FIELD not in r and not q.info[n]["blocked"]]
    studies.sort(key=lambda item:(q.info[item["issue"]]["priority"],int(item["issue"])))
    return admit(q.project,studies,q.active_rows.values(),q.ready_count)


def marker(proof):
    return {k:proof[k] for k in ("receipt","model","reason","source","basis","inputs")}
