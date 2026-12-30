"""A held ticket may open one new, read-only study. No launch authority here."""
import json
import re

from .api import data, sha, unique

MODEL = "gpt-6.3-astra"
FIELD = "astra_retry_v1"


def candidate(row):
    return (row["state"]=="held" or
            (row["state"]=="failed" and row.get("role")=="worker" and row.get("event")=="fail"))


def qa_key(reason):
    link = re.search(r"QA\.json SHA256 ([0-9a-f]{64})\Z",reason)
    return link[1] if link and reason.count("QA.json SHA256 ")==1 else None


def qa_bytes(q, key):
    from . import ticket_links
    try:
        raw = ticket_links.file(q,key+".json").read_bytes()
        return raw if sha(raw)==key else None
    except (OSError, ValueError, RuntimeError):
        return None


def qa_current(q, row):
    # The approved marker preserves the exact original reference across claims.
    marker = row.get(FIELD)
    key = qa_key(marker["reason"]) if marker else None
    return key is None or qa_bytes(q,key) is not None


def quality_hold(q, r, reason):
    """A fail callback can represent a completed experiment with no candidate."""
    key = qa_key(reason)
    if not key or r.get("candidate") or r.get("planning"):
        return False
    raw = qa_bytes(q,key)
    if raw is None:
        return False
    try:
        result = json.loads(raw,object_pairs_hook=unique)
    except (ValueError, RuntimeError):
        return False
    if not (type(result) is dict and result.get("decision")=="HOLD"
            and result.get("registered") is False and result.get("job")==r["job"]
            and result.get("base")==r["basis"] and type(result.get("seq")) is int):
        return False
    # A later job may already occupy the same actor. Consult the verified
    # first-parent chain only for this exact, digest-bound completed result.
    actor = r["thread"]
    rec = q.board.get("durable_runtime_v1",{}).get(actor,{})
    if rec.get("job")!=r["job"]:
        rec = {}
        for _,board,_ in q.store.state_history(q.rev):
            if board["seq"]<=r["seq"]:
                if board["seq"]==r["seq"]:
                    rec = board.get("durable_runtime_v1",{}).get(actor,{})
                break
    obs = rec.get("observation",{})
    return (rec.get("state")=="callback" and rec.get("role")=="worker"
            and rec["actor"]==actor and rec["job"]==r["job"]
            and rec["attempt"]==result.get("attempt") and rec["start_seq"]==result["seq"]
            and rec["callback"]==dict(seq=r["seq"],receipt=q.board["heads"][r["issue"]],
                                      event="fail",state="failed")
            and obs.get("state")=="terminal" and obs.get("outcome")=="completed")


def eligible(q, n):
    from .research_intake import study_inputs
    r = q.managed.get(n)
    if (not q.project.cfg.get(FIELD) or not r or not candidate(r)
            or r.get("released") is not True or FIELD in r or q.info[n]["blocked"]
            or r.get("role") not in ("research","worker","review")
            or r["state"]=="held" and r.get("event") not in ("finish","conflict","release","planning_hold")
            or r.get("match") in ("duplicate","suspected_duplicate")
            or n in q.outbox_hidden or n in q.reserved.values()
            or any(a["issue"]==n for a in q.active.values())):
        return None
    # Never classify prose as a clearance. Give the trusted policy the exact
    # stopped record and the current inputs. A review's own finding takes precedence.
    reason = (r.get("inspection") if r["role"]=="review" and r["event"]=="finish" else r.get("reason"))
    if not isinstance(reason,str) or not reason.strip():
        return None
    if r["state"]=="failed" and not quality_hold(q,r,reason):
        return None
    try:
        inputs = sha(data(study_inputs(q,n,r)))
    except (ValueError,OSError):
        return None
    return dict(project=q.project.identity,issue=n,role=r["role"],job=r["job"],seq=r["seq"],inputs=inputs,
                receipt=q.board["heads"][n],source=q.info[n]["source"],basis=sha(data(q.basis)),
                reason=reason,model=MODEL,model_role="worker")


def carry(previous, claimed):
    if FIELD in previous:
        claimed[FIELD] = previous[FIELD]
        claimed["astra_edit_only"] = True


def bound(row, *, next_role=None):
    """Grandfather earlier claims. New claims bind only the implementation."""
    if FIELD not in row:
        return False
    if next_role is not None:
        return next_role == "worker"
    return row.get("astra_edit_only") is not True or row.get("role") == "worker"


def request(row):
    return row[FIELD]["model"] if bound(row) else None


def ordered(q):
    from studio.scheduler import admit
    studies=[dict(role="research",issue=n) for n,r in q.managed.items()
             if candidate(r) and FIELD not in r and not q.info[n]["blocked"]]
    studies.sort(key=lambda item:(q.info[item["issue"]]["priority"],int(item["issue"])))
    return admit(q.project,studies,q.active_rows.values(),q.ready_count)


def marker(proof):
    return {k:proof[k] for k in ("receipt","model","reason","source","basis","inputs")}
