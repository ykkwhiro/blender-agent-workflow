"""Host-attested durable task admission; never invokes a provider.

The queue remains the sole job/receipt authority. This small operational
extension lives on its private CAS board, never in public config or Issue text.
A durable start is a one-shot intent, not proof a provider ran.
"""
from datetime import UTC, datetime
import re
import secrets
from pathlib import Path
from .api import data, need, sha
from .scheduler import max_effective

ACTIONS = ("durable-start", "durable-observe", "durable-callback", "durable-status")
STATES = {"intent", "unknown", "delivered", "active", "terminal", "not_delivered", "callback"}
FRESH_SECONDS = 180

def ident(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", value) is not None

def digest(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None

def stamp():
    return datetime.now(UTC).isoformat()

def endpoints(project):
    raw = project.cfg.get("durable_endpoints_v1", {})
    need(type(raw) is dict and len(raw) <= 96, "DURABLE_ENDPOINT_CONFIG")
    threads = []
    for actor, e in raw.items():
        need(ident(actor) and actor.startswith("durable-") and type(e) is dict
             and set(e) == {"role","thread","project","enabled"}
             and e["role"] in project.roles and e["project"] == project.identity
             and type(e["enabled"]) is bool and (e["thread"] is None or ident(e["thread"])),
             "DURABLE_ENDPOINT_CONFIG")
        if e["thread"] is not None: threads.append(e["thread"])
    need(len(threads) == len(set(threads)), "DURABLE_THREAD_DUPLICATE")
    need(not (set(raw) & set(threads)), "DURABLE_ACTOR_THREAD_ALIAS")
    return raw

def origin_valid(o):
    return (type(o) is dict and set(o)=={"kind","source_ref","source_revision","source_project",
            "source_board_sha","source_seq","target_project"} and o["kind"]=="component-separate-ref-v1"
            and isinstance(o["source_ref"],str) and re.fullmatch(r"heads/state/[A-Za-z0-9_.-]+",o["source_ref"])
            and isinstance(o["source_revision"],str) and re.fullmatch(r"[a-f0-9]{40}",o["source_revision"])
            and all(digest(o[k]) for k in ("source_project","source_board_sha","target_project"))
            and o["source_project"]!=o["target_project"]
            and type(o["source_seq"]) is int and o["source_seq"]>=0)

def origins(project):
    raw=project.cfg.get("migration_origins_v1",{})
    need(type(raw) is dict and all(isinstance(k,str) and re.fullmatch(r"[a-f0-9]{40}",k)
         and origin_valid(v) and v["source_ref"]!=project.state_ref for k,v in raw.items()),
         "MIGRATION_ORIGIN_CONFIG")
    return raw

def records(q):
    return q.board.get("durable_runtime_v1", {})

def validate(q):
    cfg = endpoints(q.project)
    rows = records(q)
    need(type(rows) is dict and (not rows or not q.legacy), "DURABLE_RUNTIME_SCHEMA")
    jobs, turns = [], []
    provider_keys=set();evidence_keys=set()
    # Owner comments are the ordinary durable callback receipt authority.
    # Only scan for current records; historical inspection snapshots are
    # proven on the state chain during migration.
    target_receipts={r.get("callback",{}).get("receipt") for r in rows.values()
                     if type(r) is dict and r.get("state")=="callback" and r.get("role")!="inspection"}
    receipt_bodies={}
    if target_receipts:
        for issue in q.issues.values():
            for note in issue["notes"]:
                body=note["body"]
                if note.get("user",{}).get("login")==q.project.owner:
                    h=sha(body.encode())
                    if h in target_receipts:
                        need(h not in receipt_bodies,"DURABLE_CALLBACK_RECEIPT_DUPLICATE")
                        receipt_bodies[h]=body
        if q.board["version"] == 4:
            from .ledger import receipt as ledger_receipt
            from .issue_store import encode
            for h in target_receipts & q.board["ledger"]["events"].keys():
                receipt_bodies[h] = encode(ledger_receipt(q.board, h, q.project), q.project)
        # A committed but missing owner comment remains visibly unverified.
        pending=q.board.get("pending")
        if pending and q.missing:
            body=pending["body"];h=sha(body.encode())
            if h in target_receipts:receipt_bodies.setdefault(h,body)
    for actor, r in rows.items():
        e = cfg.get(actor)
        need(type(r) is dict and e is not None and r.get("actor") == actor
             and digest(r.get("project")) and (r["project"]==q.project.identity or r.get("state")=="callback")
             and r.get("role") == e["role"]
             and r.get("endpoint") == e["thread"] and ident(r.get("endpoint"))
             and ident(r.get("job")) and digest(r.get("claim_receipt"))
             and digest(r.get("start_receipt")) and type(r.get("start_seq")) is int
             and type(r.get("claim_seq")) is int
             and 0 < r["claim_seq"] < r["start_seq"] <= q.board["seq"]
             and ident(r.get("attempt")) and r.get("state") in STATES, "DURABLE_RUNTIME_SCHEMA")
        need(set(r) <= {"actor","project","role","endpoint","job","claim_receipt","claim_seq",
                       "start_receipt","start_seq","attempt","state","created_at","observation","callback","prior_turn_hashes","provider_receipts"},
             "DURABLE_RUNTIME_SCHEMA")
        seen=r.get("prior_turn_hashes")
        need(type(seen) is list and all(digest(h) for h in seen)
             and seen==sorted(set(seen)),"DURABLE_RUNTIME_SCHEMA")
        observed_time(r.get("created_at"), enforce_fresh=False)
        receipts=r.get("provider_receipts")
        need(type(receipts) is dict,"DURABLE_PROVIDER_RECEIPT_SCHEMA")
        for key,val in receipts.items():
            need(digest(key) and type(val) is dict and set(val)=={"semantic","evidence"}
                 and digest(val["semantic"]) and digest(val["evidence"])
                 and key==bound_receipt(val["semantic"],val["evidence"])
                 and key not in provider_keys and val["evidence"] not in evidence_keys,
                 "DURABLE_PROVIDER_RECEIPT_SCHEMA")
            provider_keys.add(key);evidence_keys.add(val["evidence"])
        obs = r.get("observation")
        if obs:
            need(type(obs) is dict and set(obs) == {"state","turn","receipt","evidence","observed_at","outcome"}
                 and obs["state"] in STATES-{"intent","callback"} and digest(obs["receipt"])
                 and (obs["turn"] is None or ident(obs["turn"])), "DURABLE_OBSERVATION_SCHEMA")
            observed_time(obs["observed_at"], enforce_fresh=False)
            need(datetime.fromisoformat(obs["observed_at"])>=datetime.fromisoformat(r["created_at"]),
                 "DURABLE_OBSERVATION_BEFORE_INTENT")
            need(receipts.get(obs["receipt"])==fingerprint(r,obs),"DURABLE_PROVIDER_RECEIPT_SCHEMA")
            if obs["turn"] is not None: turns.append((r["endpoint"],obs["turn"]))
        need((r["state"] == "intent") == (obs is None), "DURABLE_OBSERVATION_SCHEMA")
        need(r["state"] == "callback" or obs is None or r["state"] == obs["state"], "DURABLE_OBSERVATION_SCHEMA")
        if r["state"] == "callback":
            cb=r.get("callback")
            need(type(cb) is dict and set(cb)=={"seq","receipt","state","event"}
                 and type(cb["seq"]) is int and r["start_seq"] < cb["seq"] <= q.board["seq"]
                 and digest(cb["receipt"]) and r["job"] not in q.active_rows, "DURABLE_CALLBACK_SCHEMA")
            if r["role"]=="inspection":
                need(cb["event"]=="inspection_callback" and cb["state"] in {"publishing","complete","held"},
                     "DURABLE_CALLBACK_EVENT")
                current=[a for a in q.inspections.values() if a.get("job")==r["job"]]
                if current and current[0].get("seq")==cb["seq"]:
                    need(current[0]["state"]==cb["state"] and receipt(q,current[0])==cb["receipt"],
                         "DURABLE_CALLBACK_RECEIPT")
            else:
                from .issue_store import decode
                need(cb["receipt"] in receipt_bodies,"DURABLE_CALLBACK_RECEIPT")
                original=decode(receipt_bodies[cb["receipt"]],q.project)
                need(original["job"]==r["job"] and original["thread"]==actor and original["role"]==r["role"]
                     and all(original[k]==cb[k] for k in ("seq","state","event")),
                     "DURABLE_CALLBACK_EVENT")
        else:
            a=q.active_rows.get(r["job"])
            need(a and a.get("thread")==actor and a["state"]=="running" and a["role"]==r["role"],
                 "DURABLE_JOB_MISMATCH")
        jobs.append(r["job"])
    need(len(jobs)==len(set(jobs)) and len(turns)==len(set(turns)), "DURABLE_RUNTIME_DUPLICATE")

def row_for_job(q, job):
    return next((r for r in records(q).values() if r["job"] == job and r["state"] != "callback"), None)

def receipt(q,r):
    from .issue_store import encode
    return sha(data(r)) if r["role"]=="inspection" else sha(encode(r,q.project).encode())

def terminal_ingress(x):
    # Producer-local clock only. Bind it to the exact record before loading
    # remote history. Never persist it or accept a timestamp from the caller.
    return (datetime.now(UTC),sha(data(x)))


def terminal_time(x, ingress):
    if ingress is None:
        return observed_time(x["observed_at"])
    received,checksum = ingress
    need(sha(data(x))==checksum,"TERMINAL_RECORD_CHANGED")
    return observed_time(x["observed_at"],received=received)


def observed_time(value,enforce_fresh=True,*,received=None):
    need(type(value) is str, "DURABLE_TIME")
    try: t=datetime.fromisoformat(value)
    except ValueError: raise ValueError("DURABLE_TIME") from None
    need(t.tzinfo is not None, "DURABLE_TIME")
    age=((received or datetime.now(UTC))-t).total_seconds()
    need(age>=0 and (not enforce_fresh or age<=FRESH_SECONDS), "DURABLE_OBSERVATION_STALE")
    return age

def project_check(q,x):
    need(x.get("project")==q.project.identity and not q.research_only and not q.legacy,
         "DURABLE_PROJECT")

def guard(q,cmd,x):
    if cmd not in ("report-finding","start","check","extend","prepare-worker","finish","fail","resume","release"):return
    if getattr(q,"_durable_internal",False):return
    cfg=endpoints(q.project);actor=x.get("thread");record=row_for_job(q,x.get("job"))
    active=q.active_rows.get(x.get("job"))
    if q.research_only and active:
        need(active["role"]=="research","RESEARCH_ONLY")
    historical_aliases=set(records(q))|{r["endpoint"] for r in records(q).values()}
    # Any native start or native mutation must prove that a lost runtime and
    # removed config did not make a durable actor appear native.
    if q.rev:verify_migration_history(q.store,(q.rev,q.board,q.issues),drained=False)
    need(not record and not (cmd=="start" and
         (actor in cfg or actor in historical_aliases or
          actor in {e["thread"] for e in cfg.values() if e["thread"] is not None})),
         "DURABLE_ENVELOPE_REQUIRED")

def handle(q,cmd,x):
    if cmd=="durable-status":
        if q.rev and not q.missing:verify_migration_history(q.store,(q.rev,q.board,q.issues),drained=False)
        return status(q)
    project_check(q,x)
    need(not q.missing, "PENDING_COMMENT")
    verify_migration_history(q.store,(q.rev,q.board,q.issues),drained=False)
    if cmd=="durable-start": return start(q,x)
    if cmd=="durable-observe": return observe(q,x)
    if cmd=="durable-callback": return callback(q,x)
    raise ValueError("DURABLE_ACTION")

def start(q,x):
    need(set(x)=={"project","job","actor","claim_seq","claim_receipt"}, "DURABLE_START_FIELDS")
    e=endpoints(q.project).get(x["actor"]);a=q.active_rows.get(x["job"])
    need(e and e["enabled"] and e["thread"] is not None, "DURABLE_ENDPOINT_UNCONNECTED")
    need(a and a["state"]=="assigned" and a["role"]==e["role"] and not a.get("quality_pending") and not a.get("planning"),
         "DURABLE_JOB_NOT_ASSIGNABLE")
    need(x["claim_seq"]==a["seq"] and x["claim_receipt"]==receipt(q,a), "DURABLE_STALE_CLAIM")
    prior=records(q).get(x["actor"])
    need(not prior or prior["state"]=="callback", "DURABLE_ACTOR_BUSY")
    need(not row_for_job(q,x["job"]), "DURABLE_ALREADY_ADMITTED")
    need(all(a.get("thread") not in (x["actor"],e["thread"]) for a in q.active_rows.values()), "THREAD_BUSY")
    q._durable_pending={"project":q.project.identity,"actor":x["actor"],"endpoint":e["thread"],
        "role":e["role"],"job":x["job"],"claim_seq":x["claim_seq"],"claim_receipt":x["claim_receipt"],
        "attempt":secrets.token_hex(16),"state":"intent","created_at":stamp(),
        "prior_turn_hashes":sorted(set(prior["prior_turn_hashes"])|
            ({sha(data(prior["observation"]["turn"]))} if prior["observation"]["turn"] is not None else set())) if prior else [],
        "provider_receipts":dict(prior["provider_receipts"]) if prior else {}}
    q._durable_internal=True
    # Existing start enforces role, reservation, source and independent reviewer.
    try: return q.handle("start",{"job":x["job"],"thread":x["actor"]})
    finally: q._durable_internal=False;q._durable_pending=None

def on_transition(q,r,event,reply):
    # Called after the existing row timestamp/seq have been assigned, before
    # its same CAS. No intent for a rejected or stale start.
    pending=getattr(q,"_durable_pending",None)
    if pending and r.get("job")==pending["job"] and r.get("state")=="running" and reply.get("run") is True:
        pending.update(start_seq=r["seq"],start_receipt=receipt(q,r))
        q.board.setdefault("durable_runtime_v1",{})[pending["actor"]]=pending
        reply["durable_launch"]={k:pending[k] for k in
            ("project","actor","endpoint","role","job","attempt","start_seq","start_receipt")}
        reply["durable_launch"].update(one_shot=True,provider_invoked=False)
    cb=getattr(q,"_durable_finishing",None)
    if cb and r.get("job")==cb["job"] and r.get("state") not in ("assigned","running"):
        cb["state"]="callback"
        cb["callback"]={"seq":r["seq"],"receipt":receipt(q,r),"state":r["state"],"event":event}

def match(q,x):
    row=records(q).get(x["actor"])
    need(row and row["state"]!="callback" and
         all(x[k]==row[k] for k in ("actor","project","job","attempt","endpoint","start_receipt")),
         "DURABLE_STALE_ATTEMPT")
    return row

def fingerprint(row,obs):
    semantic=sha(data({k:row[k] for k in ("project","actor","job","attempt","endpoint","start_receipt")}|
                      {k:obs[k] for k in ("state","turn","outcome")}))
    return dict(semantic=semantic,evidence=obs["evidence"])


def bound_receipt(semantic,evidence):
    return sha(data({"semantic":semantic,"evidence":evidence}))


def provider_receipt(row,state,turn,outcome,evidence):
    fp=fingerprint(row,dict(state=state,turn=turn,outcome=outcome,evidence=evidence))
    return bound_receipt(fp["semantic"],fp["evidence"])


def receipt_is_new(rows,row,obs):
    fp=fingerprint(row,obs);key=obs["receipt"]
    need(digest(fp["evidence"]) and key==bound_receipt(fp["semantic"],fp["evidence"]),
         "DURABLE_PROVIDER_RECEIPT_BINDING")
    for other in rows.values():
        for k,v in other["provider_receipts"].items():
            if k==key or v["evidence"]==fp["evidence"]:
                need(other is row and k==key and v==fp,"DURABLE_PROVIDER_RECEIPT_REUSE")
                return False
    return True


def observe(q,x):
    need(set(x)=={"project","actor","job","attempt","endpoint","start_receipt","state","turn",
                  "provider_receipt","provider_evidence","observed_at","outcome"}, "DURABLE_OBSERVE_FIELDS")
    row=match(q,x);state=x["state"];turn=x["turn"];outcome=x["outcome"]
    need(state in STATES-{"intent","callback"} and digest(x["provider_receipt"]) and digest(x["provider_evidence"]), "DURABLE_OBSERVATION")
    need((state in ("unknown","not_delivered") and turn is None and outcome is None)
         or (state in ("delivered","active") and ident(turn) and outcome is None)
         or (state=="terminal" and ident(turn) and outcome in ("completed","failed","cancelled")),
         "DURABLE_PROVIDER_STATUS")
    obs=dict(state=state,turn=turn,receipt=x["provider_receipt"],evidence=x["provider_evidence"],observed_at=x["observed_at"],outcome=outcome)
    old=row.get("observation")
    # Same immutable receipt may be retried with another timestamp, never
    # advancing its semantic state or refreshing its observed freshness.
    if not receipt_is_new(records(q),row,obs):
        return dict(replayed=True,state=row["state"],seq=q.board["seq"],launch=False,run=False)
    terminal_time(x,getattr(q,"_terminal_ingress",None) if state=="terminal" else None)
    need(datetime.fromisoformat(obs["observed_at"])>=datetime.fromisoformat(row["created_at"]),
         "DURABLE_OBSERVATION_BEFORE_INTENT")
    if old:
        need(datetime.fromisoformat(obs["observed_at"]) > datetime.fromisoformat(old["observed_at"]),
             "DURABLE_OBSERVATION_ORDER")
        need(old["turn"] is None or turn==old["turn"], "DURABLE_WRONG_TURN")
    allowed={"intent":{"unknown","delivered","active","terminal","not_delivered"},
             "unknown":{"unknown","delivered","active","terminal","not_delivered"},
             "delivered":{"delivered","active","terminal"},"active":{"active","terminal"},
             "terminal":set(),"not_delivered":set()}
    need(state in allowed[row["state"]], "DURABLE_OBSERVATION_TRANSITION")
    if turn:
        need(sha(data(turn)) not in row["prior_turn_hashes"],"DURABLE_REPLAYED_TURN")
        need(all(other is row or other.get("endpoint")!=row["endpoint"] or
                 (other.get("observation") or {}).get("turn")!=turn for other in records(q).values()),
             "DURABLE_TURN_BUSY")
    row["provider_receipts"][obs["receipt"]]=fingerprint(row,obs)
    row["observation"]=obs;row["state"]=state
    q.store.authorize();q.board["seq"]+=1;q.board["transition"]=secrets.token_hex(16)
    q.store.commit(q.rev,q.board)
    return dict(seq=q.board["seq"],state=state,launch=False,run=False,host_attested=True)

def callback(q,x):
    need(set(x)=={"project","actor","job","attempt","endpoint","start_receipt","turn","provider_receipt",
                  "operation","payload"}, "DURABLE_CALLBACK_FIELDS")
    row=match(q,x);obs=row.get("observation") or {};op=x["operation"];payload=x["payload"]
    need(op in ("check","extend","finish","fail","report-finding") and type(payload) is dict and
         not ({"job","thread"} & set(payload)), "DURABLE_CALLBACK_FIELDS")
    need(obs.get("receipt")==x["provider_receipt"] and obs.get("turn")==x["turn"],
         "DURABLE_WRONG_TURN")
    if op=="report-finding":
        need(row["role"]=="inspection" and row["state"]=="active", "STREAM_ACTIVE_INSPECTION")
        observed_time(obs["observed_at"])
    elif op in ("check","extend"):
        need(row["state"] in ("active","delivered"), "DURABLE_NOT_EXECUTING")
        observed_time(obs["observed_at"])
    elif op=="finish":
        need(row["state"]=="terminal" and obs["outcome"]=="completed", "DURABLE_TERMINAL_REQUIRED")
    else:
        need(row["state"] in ("terminal","not_delivered"), "DURABLE_TERMINAL_REQUIRED")
    q._durable_internal=True
    q._durable_finishing=row if op in ("finish","fail") else None
    try: return q.handle(op,payload|{"job":row["job"],"thread":row["actor"]})
    finally: q._durable_internal=False;q._durable_finishing=None

def status(q):
    cfg=endpoints(q.project);rows=records(q)
    pending = getattr(q,"pending_promotion",None)
    actual={k:0 for k in q.project.roles};assigned={k:0 for k in q.project.roles}
    native={k:0 for k in q.project.roles};views=[];states={};inventory=[]
    live_jobs={r["job"]:r for r in rows.values() if r["state"]!="callback"}
    for a in q.active_rows.values():
        assigned[a["role"]]+=1
        if a["job"] not in live_jobs and a["state"]=="running":native[a["role"]]+=1
    for actor,e in cfg.items():
        r=rows.get(actor)
        if not r:s="idle" if e["enabled"] and e["thread"] is not None else "unconnected"
        elif r["state"]=="callback":
            s="callback_unverified" if q.missing or (pending and pending["receipt"]==r["callback"]["receipt"]) else "callback_verified"
        else:
            s=r["state"]
            if s=="active" and observed_time(r["observation"]["observed_at"],False)>FRESH_SECONDS:s="stale"
            if s=="active" and not q.missing:actual[r["role"]]+=1
            obs=r.get("observation")
            if s in ("active","delivered","terminal","not_delivered") and obs and not q.missing:
                if observed_time(obs["observed_at"],False)<=FRESH_SECONDS:
                    observed={"active":"running","delivered":"starting","terminal":
                              {"completed":"succeeded","failed":"failed","cancelled":"stopped"}.get(obs["outcome"]),
                              "not_delivered":"stopped"}[s]
                    inventory.append({"job":r["job"],"role":r["role"],"thread":actor,"state":observed,
                                      "heartbeat_at":obs["observed_at"]})
        native_busy=any(a["state"]=="running" and a["job"] not in live_jobs and
                        a.get("thread") in (actor,e["thread"]) for a in q.active_rows.values())
        if native_busy and s in ("idle","callback_verified"):s="native_busy"
        states[s]=states.get(s,0)+1
        views.append(dict(actor=actor,role=e["role"],endpoint=e["thread"],state=s,
                          available=(not pending and not q.missing and s in ("idle","callback_verified") and e["enabled"] and e["thread"] is not None),
                          **({"job":r["job"],"attempt":r["attempt"],"start_receipt":r["start_receipt"],
                              "observation":r.get("observation"),"callback":r.get("callback")} if r else {})))
    # Only host-attested fresh active turns count as observed. Native actor
    # execution requires its own live inventory; a queue start is not proof.
    return {"project":q.project.identity,"seq":q.board["seq"],"producer_authority":1,
            "producer_actual_running":None,"configured_total":q.project.total_limit,
            "configured_roles":q.project.capacity,"effective_max":max_effective(q.project),
            "queue_reserved_by_role":assigned,"native_queue_running_unverified":native,
            "durable_observed_active":actual,"actual_running_total":None if any(native.values()) or q.missing or any(states.get(k,0) for k in ("intent","unknown","delivered","stale")) else sum(actual.values()),
            "durable_actual_running_workers":actual.get("worker",0),
            "actual_running_lower_bound":sum(actual.values()),"coverage":"host_attested_durable_only",
            "monitor_runtime":{"project":q.project.identity,"coverage":"partial","observed_at":stamp(),"actors":inventory},
            **({"reconcile":True,"promotion_unconfirmed":True} if pending else {}),
            "endpoint_states":states,"endpoints":views,"pending_receipt":bool(q.missing),"history_unverified":bool(q.missing),
            "launch":False,"run":False}


def inspection_proof(q,before,after,row,newer,expected):
    """Permit the exact durable addition to an otherwise strict lifecycle edge."""
    old=before.get("durable_runtime_v1",{});new=after.get("durable_runtime_v1",{})
    if old==new:
        return
    actor=newer.get("thread")
    rec=new.get(actor)
    need(rec and all(new.get(k)==v for k,v in old.items() if k!=actor)
         and set(new)==set(old)|{actor}
         and rec["actor"]==actor and rec["project"]==after["project"]
         and rec["role"]=="inspection" and rec["job"]==newer["job"],
         "INSPECTION_DURABLE_EDGE")
    prior=old.get(actor)
    if newer["state"]=="running":
        need(not prior or prior["state"]=="callback","INSPECTION_DURABLE_BUSY")
        need(rec["state"]=="intent" and rec["claim_seq"]==row["seq"]
             and rec["claim_receipt"]==receipt(q,row) and rec["start_seq"]==newer["seq"]
             and rec["start_receipt"]==receipt(q,newer)
             and rec["provider_receipts"]==(prior["provider_receipts"] if prior else {})
             and set(rec)=={"actor","project","role","endpoint","job","claim_receipt","claim_seq",
                            "start_receipt","start_seq","attempt","state","created_at","prior_turn_hashes","provider_receipts"},
             "INSPECTION_DURABLE_START")
    elif newer["state"]=="complete":
        obs=(prior or {}).get("observation") or {}
        need(prior and prior["state"]=="terminal" and obs.get("outcome")=="completed"
             and prior["job"]==row["job"] and rec==dict(prior,state="callback",callback={
                 "seq":newer["seq"],"receipt":receipt(q,newer),"state":"complete","event":"inspection_callback"}),
             "INSPECTION_DURABLE_FINISH")
    else:
        raise ValueError("INSPECTION_DURABLE_EDGE")
    expected["durable_runtime_v1"]=new


def migration_config(old,new,expected):
    """Only endpoint self-identity changes as part of an existing migration."""
    if "durable_endpoints_v1" in old.cfg:
        expected["durable_endpoints_v1"]={a:dict(e,project=new.identity) for a,e in endpoints(old).items()}
    need(expected.get("durable_endpoints_v1")==new.cfg.get("durable_endpoints_v1"),
         "DURABLE_MIGRATION_ENDPOINT_CHANGED")


def migration_records(before,after):
    """A migration cannot rewrite/delete receipts or recycle unconfirmed work."""
    orig=before.get("durable_runtime_v1",{})
    need(all(r["state"]=="callback" for r in orig.values()),"DURABLE_MIGRATION_NOT_DRAINED")
    need(data(orig)==data(after.get("durable_runtime_v1",{})),"DURABLE_MIGRATION_HISTORY_CHANGED")
    return sha(data(orig))


def _historical_record(board,actor,job,role,issues,project,issue=None,evidence=None):
    if role=="inspection":
        rows=[r for r in board["inspection_events"].values() if r.get("job")==job]
        need(len(rows)==1,"DURABLE_HISTORY_ROW")
        return rows[0]
    from .issue_store import decode
    issue=issue or board["active"][job]["issue"]
    h=board["heads"][issue]
    if board["version"] == 4:
        from .ledger import receipt as ledger_receipt
        original = ledger_receipt(board, h, project)
        need(original["issue"] == issue, "LEDGER_HISTORY_SUBJECT")
        return original
    notes=[c for c in issues[issue]["notes"]
           if c.get("user",{}).get("login")==project.owner and sha(c["body"].encode())==h]
    need(len(notes)==1,"DURABLE_HISTORY_RECEIPT")
    if evidence is not None:evidence.add(owner_receipt_key(issue,notes[0]))
    return decode(notes[0]["body"],project)


def owner_receipt_key(issue,note):
    return (str(issue),str(note["user"]["login"]),str(note["id"]),sha(note["body"].encode()),
            str(note.get("updated_at") or ""))


def receipt_evidence_index(issues,owner):
    index={}
    for issue,row in issues.items():
        for note in row["notes"]:
            if note.get("user",{}).get("login")==owner:
                key=owner_receipt_key(issue,note)
                index.setdefault((key[0],key[1],key[3]),[]).append(key)
    return index


def evidence_current(receipts,index):
    # A duplicate, deleted, edited or replaced historical owner receipt
    # disqualifies the cached prefix. Cold proof rechecks the actual notes.
    return all(index.get((key[0],key[1],key[3]))==[key] for key in receipts)


def _proof_version():
    return sha(b"".join((Path(__file__).parent/f).read_bytes()
                         for f in ("research_evidence.py","inspection_inputs.py","same_ref.py","ledger.py","promotion.py","durable.py","project.py","issue_store.py","api.py","producer_session.py",
                                   "history_cache.py","dispatch.py","inspection_flow.py","control.py")))
_PROOF_VERSION=_proof_version()

def history_key(project):
    return (project.repository,project.state_ref,project.identity,_PROOF_VERSION,
            sha(data(project.cfg.get("durable_endpoints_v1",{}))),sha(data(origins(project))))


def verify_migration_history(reader, snapshot, *, drained=True, expected_parent=None, _origin_seen=None, _source_ref=None, audit_legacy=False):
    """Prove terminal runtime from the pinned first-parent CAS lineage.

    Provider evidence itself remains a trusted host attestation. Historical
    queue receipt/turn bytes must survive every intervening CAS unchanged
    except the precise lifecycle operations; source drift invalidates plan.
    """
    tip,board,issues=snapshot
    # Do not skip the history just because the current tip lacks the field:
    # removing the last runtime record must not disable its proof.
    if drained:migration_records(board,board)
    p=reader.project
    from . import same_ref, inspection_inputs, research_evidence
    if _source_ref is None:
        same_ref.current(p,tip,board,issues)
    # A normal v3 cache authenticates durable endpoints only. It cannot
    # establish completeness of native historical heads at a v4 cutover.
    audit_legacy = audit_legacy or board["version"] == 4
    from .history_cache import Anchor,ProofCache
    cache=getattr(reader,"_proof_cache",None)
    # Only a real process-local cache object is accepted; no request fields or
    # on-disk state can supply an anchor. The uncached CLI is unchanged.
    cache=cache if type(cache) is ProofCache and _origin_seen is None else None
    key=history_key(p) if cache else None
    known=cache.anchor if cache and type(cache.anchor) is Anchor and cache.anchor.intact() else None
    # Same-repository/ref continuity survives a config change; it disables
    # shortcutting but does not authorize a ref fork that loses the anchor.
    known=known if known and known.key[:2]==key[:2] else None
    anchor=known if known and known.key==key and not (audit_legacy and board["version"]!=4) else None
    anchor_seen=False;anchor_mismatch=False
    child=None;expected=tip;seq=board["seq"];visited=[];mode="full";root=None
    receipt_evidence=set();origin_refs=set();origin_ref_reads=0;source_history_reads=0
    current_index=receipt_evidence_index(issues,p.owner) if cache or audit_legacy else None
    def check_source_refs(refs):
        nonlocal origin_ref_reads
        for ref,source in refs:
            origin_ref_reads+=1
            if reader.origin_ref(ref)!=source:return False
        return True
    def finish(root,seed,skip_last=False):
        nodes=visited[:-1] if skip_last else visited
        chain=seed
        for rev,bhash in reversed(nodes):chain=sha(data([chain,rev,bhash]))
        if cache:
            reader._proof_candidate=Anchor.make(key,tip,board["seq"],sha(data(board)),
                sha(data(board.get("durable_runtime_v1",{}))),root,chain,tuple(receipt_evidence),tuple(origin_refs))
            reader._proof_stats={"mode":mode,"visited":len(visited),"history_reads":2*len(visited)+source_history_reads,"origin_ref_reads":origin_ref_reads}
        return {"root":root,"chain_sha":chain,"receipts":tuple(receipt_evidence),"origins":tuple(origin_refs),
                "history_reads":2*len(visited)+source_history_reads,"origin_ref_reads":origin_ref_reads}
    for rev,cur,parent in reader.state_history(tip):
        need(rev==expected and cur["seq"]==seq,"DURABLE_HISTORY_CHAIN")
        if audit_legacy and cur["version"] != 4:
            # Every native or durable head must still have one exact owner
            # receipt. A pending body or later head cannot fill the gap.
            from .ledger import verify_legacy_step
            verify_legacy_step(p, cur, child, current_index, receipt_evidence)
        visited.append((rev,sha(data(cur))))
        if child is None:
            need(data(cur)==data(board),"DURABLE_HISTORY_TIP")
            if expected_parent is not None:need(parent==expected_parent,"DURABLE_POST_CAS_PARENT")
        else:
            same_ref.edge(p,rev,cur,visited[-2][0],child)
            inspection_inputs.edge(p,cur,child)
            research_evidence.edge(cur,child)
            if 4 in (child["version"], cur["version"]):
                from .ledger import edge
                edge(p, rev, cur, child, issues)
            need(cur.get("migration_origin_v1")==child.get("migration_origin_v1"),"MIGRATION_ORIGIN_CHANGED")
            old=cur.get("durable_runtime_v1",{});new=child.get("durable_runtime_v1",{})
            need(set(old)<=set(new),"DURABLE_HISTORY_DELETED")
            changed=[a for a in new if new[a]!=old.get(a)]
            need(len(changed)<=1,"DURABLE_HISTORY_MIXED")
            if child.get("project")!=cur.get("project"):
                migration_records(cur,child)
            for actor in changed:
                r=new[actor];prior=old.get(actor);s=r["state"]
                need(r["actor"]==actor,"DURABLE_HISTORY_ACTOR")
                if s=="intent":
                    need(not prior or prior["state"]=="callback","DURABLE_HISTORY_BUSY")
                    a=_historical_record(cur,actor,r["job"],r["role"],issues,p,evidence=receipt_evidence)
                    b=_historical_record(child,actor,r["job"],r["role"],issues,p,evidence=receipt_evidence)
                    h=lambda v: receipt(type("Historical",(),{"project":p})(),v)
                    prev_hashes=set(prior["prior_turn_hashes"]) if prior else set()
                    if prior and prior["observation"]["turn"] is not None:
                        prev_hashes.add(sha(data(prior["observation"]["turn"])))
                    need(r["project"]==cur["project"] and r["role"]==a["role"]==b["role"]
                         and a["job"]==b["job"]==r["job"]
                         and a["state"]=="assigned" and b["state"]=="running" and b["thread"]==actor
                         and datetime.fromisoformat(a["at"])<=datetime.fromisoformat(r["created_at"])<=datetime.fromisoformat(b["at"])
                         and r["claim_seq"]==a["seq"] and r["claim_receipt"]==h(a)
                         and r["start_seq"]==b["seq"]==child["seq"] and r["start_receipt"]==h(b)
                         and r["prior_turn_hashes"]==sorted(prev_hashes)
                         and r["provider_receipts"]==(prior["provider_receipts"] if prior else {}),"DURABLE_HISTORY_START")
                elif s=="callback":
                    need(prior and prior["state"] in ("terminal","not_delivered"),"DURABLE_HISTORY_CALLBACK")
                    issue=cur["active"][r["job"]]["issue"] if r["role"]!="inspection" else None
                    b=_historical_record(child,actor,r["job"],r["role"],issues,p,issue,evidence=receipt_evidence)
                    h=receipt(type("Historical",(),{"project":p})(),b)
                    cb=r["callback"]
                    need(r==dict(prior,state="callback",callback=cb) and
                         b["role"]==r["role"] and b["job"]==r["job"] and b["thread"]==actor
                         and b["state"] not in ("assigned","running") and cb["state"]==b["state"]
                         and cb["seq"]==b["seq"]==child["seq"] and cb["receipt"]==h
                         and cb["event"]==("inspection_callback" if r["role"]=="inspection" else b["event"])
                         and ((prior["state"]=="terminal" and prior["observation"]["outcome"]=="completed") or
                              (b["state"]=="held" if r["role"]=="inspection" else b["event"]=="fail")),
                         "DURABLE_HISTORY_CALLBACK")
                else:
                    need(prior and prior["state"] in ("intent","unknown","delivered","active"),"DURABLE_HISTORY_OBSERVE")
                    obs=r["observation"];prev=prior.get("observation")
                    allowed={"intent":{"unknown","delivered","active","terminal","not_delivered"},
                             "unknown":{"unknown","delivered","active","terminal","not_delivered"},
                             "delivered":{"delivered","active","terminal"},"active":{"active","terminal"}}
                    need(receipt_is_new(old,prior,obs),"DURABLE_HISTORY_RECEIPT_REPLAY")
                    expected_receipts=prior["provider_receipts"]|{obs["receipt"]:fingerprint(r,obs)}
                    need(r==dict(prior,state=s,observation=obs,provider_receipts=expected_receipts) and obs["state"]==s
                         and s in allowed[prior["state"]] and digest(obs["receipt"])
                         and ((s in ("unknown","not_delivered") and obs["turn"] is None and obs["outcome"] is None)
                              or (s in ("delivered","active") and ident(obs["turn"]) and obs["outcome"] is None)
                              or (s=="terminal" and ident(obs["turn"]) and obs["outcome"] in ("completed","failed","cancelled")))
                         and datetime.fromisoformat(obs["observed_at"])>=datetime.fromisoformat(r["created_at"])
                         and (not prev or (datetime.fromisoformat(obs["observed_at"])>datetime.fromisoformat(prev["observed_at"])
                                          and (prev["turn"] is None or obs["turn"]==prev["turn"])))
                         and (obs["turn"] is None or sha(data(obs["turn"])) not in r["prior_turn_hashes"]),
                         "DURABLE_HISTORY_OBSERVE")
        if known and rev==known.revision:
            anchor_seen=True
            match=(cur["seq"]==known.sequence and visited[-1][1]==known.board_sha
                   and sha(data(cur.get("durable_runtime_v1",{})))==known.runtime_sha
                   and digest(known.chain_sha) and ident(known.root))
            anchor_mismatch=not match
            # Same key only: the immutable blob is fetched again and every
            # child edge to it has already been proved.
            if anchor and match and evidence_current(anchor.receipts,current_index) and check_source_refs(anchor.origins):
                receipt_evidence.update(anchor.receipts);origin_refs.update(anchor.origins)
                mode="anchored";return finish(anchor.root,anchor.chain_sha,True)
        if parent is None:
            need(cur["version"] != 4, "LEDGER_UNANCHORED")
            need(not known or anchor_seen,"DURABLE_HISTORY_ANCHOR_FORK")
            need(not anchor_mismatch,"DURABLE_HISTORY_ANCHOR_CONTENT")
            embedded=cur.get("migration_origin_v1");legacy=origins(p).get(rev)
            need(not embedded or not legacy or embedded==legacy,"MIGRATION_ORIGIN_CONFLICT")
            origin=embedded or legacy
            if origin:
                need(origin_valid(origin) and origin["target_project"]==cur.get("project")
                     and origin["source_seq"]==cur["seq"]
                     and origin["source_ref"]!=(_source_ref or p.state_ref),"MIGRATION_ORIGIN_SCHEMA")
                source=origin["source_revision"];source_ref=origin["source_ref"]
                seen=set(_origin_seen or ())|{tip,rev}
                need(source not in seen and len(seen)<32,"MIGRATION_ORIGIN_CYCLE")
                need(check_source_refs(((source_ref,source),)),"MIGRATION_ORIGIN_SOURCE_REF")
                source_rev,source_board,_=next(iter(reader.state_history(source)));source_history_reads+=2
                need(source_rev==source and source_board["seq"]==origin["source_seq"]
                     and source_board.get("project")==origin["source_project"]
                     and sha(data(source_board))==origin["source_board_sha"] and not source_board["active"]
                     and all(e["state"] not in ("assigned","running","publishing")
                             for e in source_board.get("inspection_events",{}).values()),"MIGRATION_ORIGIN_SOURCE_BOARD")
                expected_root=dict(source_board,project=origin["target_project"],active={})
                if embedded:expected_root["migration_origin_v1"]=origin
                need(data(expected_root)==data(cur),"MIGRATION_ORIGIN_ROOT_TRANSFORM")
                migration_records(source_board,cur)
                # The old migration's drained owner heads are mutable
                # dependencies too. Cache them exactly like durable receipts.
                from .issue_store import read_records
                rows,missing=read_records(source_board,issues,p)
                need(not missing and all(r["state"] not in ("assigned","running","review_wait")
                     for r in rows.values()),"MIGRATION_ORIGIN_DRAIN")
                for issue,h in source_board["heads"].items():
                    notes=[c for c in issues[issue]["notes"] if c.get("user",{}).get("login")==p.owner
                           and sha(c["body"].encode())==h]
                    need(len(notes)==1,"MIGRATION_ORIGIN_DRAIN_RECEIPT")
                    receipt_evidence.add(owner_receipt_key(issue,notes[0]))
                prior=verify_migration_history(reader,(source,source_board,issues),drained=True,
                         _origin_seen=seen,_source_ref=source_ref,audit_legacy=audit_legacy)
                receipt_evidence.update(prior["receipts"]);origin_refs.update(prior["origins"])
                source_history_reads+=prior["history_reads"];origin_ref_reads+=prior["origin_ref_reads"]
                origin_refs.add((source_ref,source))
                return finish(prior["root"],sha(data(["component-origin-v1",source,prior["chain_sha"]])))
            # A separate-ref origin above recursively proves the registration
            # on the source ref and pins its exact events. A native root cannot.
            need(not inspection_inputs.selected(cur),"INSPECTION_INPUT_UNANCHORED")
            need(research_evidence.REGISTRY not in cur,"RESEARCH_REGISTRY_UNANCHORED")
            need(not cur.get("durable_runtime_v1") and cur["seq"] in (0,1),"DURABLE_HISTORY_TRUNCATED")
            return finish(rev,sha(data(["durable-history-root",rev])))
        expected,seq,child=parent,seq-1,cur
    raise ValueError("DURABLE_HISTORY_TRUNCATED")
