"""Single observation to a deterministic private production report. No sender or dispatcher."""
import argparse
import fcntl
import json
import os
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from . import human_notify, monitor
from .api import data, need, sha, unique
from .dispatch import Queue
from .durable import digest
from .human_signal_adapter import private_dir, read_envelope, read_private, safe_regular
from .monitor import fmt, parse_time, safe_time

PRODUCTION = {"inspection", "research", "worker"}  # worker includes direct planning
RETRIES = {"retry", "resume", "stale_research", "stale_comparison", "conflict",
           "planning_wait", "worker_research", "planning_hold", "fail", "release"}
SOURCES = ("work", "local", "replay")


def execution(q, runtime, now, limits):
    """Only count distinct running actors matching the current durable start."""
    if q is None or runtime["quality"] != "confirmed":
        return None, "snapshot_unknown" if q is None else runtime["reason"] or "inventory_unknown"
    actors = runtime["records"]
    threads, matched = set(), {}
    for key, a in actors.items():
        if a.get("ended_at") and (a["state"] not in monitor.TERMINAL or
                (a.get("started_at") and parse_time(a["started_at"]) > parse_time(a["ended_at"]))):
            return None, "execution_time_uncertain"
        if a["state"] != "running":
            continue
        r = q.active_rows.get(key)
        if (not r or r["state"] != "running" or r["thread"] != a["thread"]
                or r["role"] != a["role"] or a["thread"] in threads):
            return None, "execution_identity_uncertain"
        threads.add(a["thread"])
        if r.get("event") == "start" and a.get("started_at") and parse_time(a["started_at"]) < parse_time(r["at"]):
            return None, "execution_time_uncertain"
        if a.get("heartbeat_at") and (now-parse_time(a["heartbeat_at"])).total_seconds() >= limits["heartbeat_s"]:
            return None, "heartbeat_stale"
        if r["role"] in PRODUCTION:
            matched[key] = [r["thread"], r["role"]]
    return matched, None


def refill(previous, runtime, matched, target, source, max_gap):
    """Measure observed slot replacement, not causal assignment or ledger latency."""
    at = runtime.get("observed_at")
    current = dict(source=source, target=target, at=at, running=matched, pending=[])
    result = dict(samples=[], pending=[], status="baseline")
    if matched is None:
        return result | {"status": "unknown"}, None
    if not previous or previous["source"] != source or previous["target"] != target:
        return result, current
    start, end = parse_time(previous["at"]), parse_time(at)
    need(end >= start,"EXECUTION_CLOCK_REVERSED")
    if (end-start).total_seconds() > max_gap:
        return result | {"status": "observation_gap"}, current
    old = previous["running"]
    if end == start:
        need(old == matched, "CONFLICTING_EXECUTION_SAMPLES")
        return result | {"status":"replay", "pending":previous["pending"]}, previous
    events = []
    for key in sorted(set(old) | set(matched)):
        if key in old and key in matched:
            if old[key] != matched[key]:
                return result | {"status":"identity_changed"}, current
            continue
        actor = runtime["records"].get(key)
        leaving = key in old
        if leaving and (not actor or actor["state"] not in monitor.TERMINAL
                        or [actor["thread"],actor["role"]] != old[key]):
            return result | {"status":"missing_terminal"}, current
        stamp = safe_time(actor.get("ended_at" if leaving else "started_at"), end)
        if stamp is None or stamp < start:
            return result | {"status":"unmeasured_transition"}, current
        events.append((stamp, -1 if leaving else 1, key))
    pending = list(previous["pending"])
    count = len(old)
    for stamp, delta, key in sorted(events):
        count += delta
        if delta < 0 and count < target:
            pending.append(dict(job=key, ended_at=fmt(stamp)))
        elif delta > 0 and pending:
            gap = pending.pop(0)
            elapsed = (stamp-parse_time(gap["ended_at"])).total_seconds()
            result["samples"].append(gap | dict(replacement_job=key, started_at=fmt(stamp), seconds=elapsed))
    current["pending"] = pending
    return result | {"pending":pending, "status":"observed"}, current


def waiting(q, metrics):
    """An option is not a free slot. Preserve the scheduler's actual admission."""
    busy = Counter(r["role"] for r in q.active_rows.values())
    free = Counter(r["role"] for r in q.work_routes)
    routes = q.project.cfg.get("work_routes_v1")
    configured = Counter(r.get("role") for r in routes.values()
                         if isinstance(r, dict) and isinstance(r.get("role"),str)
                         and r.get("project")==q.project.identity and r.get("enabled") is True
                         ) if isinstance(routes, dict) else Counter()
    rows = []
    for o in q.options:
        role = o["role"]
        if q.legacy or q.missing or q.pending_promotion or q.outbox_status.get("hard_block") or q.outbox_status.get("completed_unregistered"):
            reason = "queue_reconciliation"
        elif o in q.eligible:
            reason = "eligible"
        elif any(w["role"] == role and w["issue"] == o["issue"] for w in q.route_waiting):
            reason = ("route_unregistered" if not configured[role] else
                      "independent_actor_required" if free[role] else
                      "route_busy_or_unavailable" if busy[role] else "route_unavailable")
        elif len(q.active_rows) >= q.project.total_limit:
            reason = "total_capacity"
        elif busy[role] >= q.project.capacity[role]:
            reason = "role_capacity"
        elif role=="research" and not metrics["flow"]["research_backlog"]["headroom"]:
            reason = "research_backlog"
        else:
            reason = "model_lane_or_policy"
        rows.append(dict(issue=o["issue"], role=role, reason=reason))
    for n, reason in q.blocked.items():
        if reason == "reservation_conflict":
            rows.append(dict(issue=n, role="worker", reason=reason))
    return rows, dict(free)


def check_outputs(checks, q, now, limit):
    """Current host measurements only. No file or URI in a report is opened."""
    result = dict(status="unobserved", storage=None, patches={})
    if not checks or q is None:
        return result
    at = safe_time(checks.get("observed_at"), now)
    if (not at or (now-at).total_seconds()>limit or checks.get("project")!=q.project.identity
            or checks.get("ref")!=q.rev or checks.get("seq")!=q.board["seq"]):
        return result | {"status":"stale_or_unbound"}
    if "storage" in checks:
        free, required = (checks["storage"][k] for k in ("free_bytes","required_bytes"))
        need(all(type(v) is int and v>=0 for v in (free,required)), "STORAGE_MEASUREMENT")
        result["storage"] = dict(free_bytes=free, required_bytes=required,
                                 status="insufficient" if free<required else "sufficient")
    for n, actual in checks.get("patches",{}).items():
        if n in q.archived:
            continue
        expected = q.rows.get(n,{}).get("patch_sha256")
        need(actual is None or digest(actual), "PATCH_MEASUREMENT")
        result["patches"][n] = ("unbound" if not digest(expected) else "missing" if actual is None
                                else "match" if expected==actual else "mismatch")
    return result | {"status":"current"}


def decisions(report, issued):
    """Deduplicate generated drafts, without fabricating delivery or acknowledgment."""
    drafts = []
    seen = {k:list(v) for k,v in issued.items() if report["incidents"][k]["status"]!="resolved"}
    for p in report["proposals"]:
        item, k = p["notification"], p["incident"]
        if item["category"] != "decision" and not (item["domain"]=="signal" and item["category"]=="blocker"):
            continue
        key = sha(data([k,p["episode"],item["severity"],item["deadline"],item["reason"],item["recommended_action"]]))
        if key in seen.setdefault(k,[]):
            continue
        seen[k].append(key)
        drafts.append(dict(id=key, code=item["code"], subject=item["subject"], severity=item["severity"],
                           deadline=item["deadline"], reason=item["reason"], human_action=item["recommended_action"]))
    return drafts, seen


def report(project, payload, previous=None, *, source="replay", target=7, now=None, signals=None):
    now = now or datetime.now(UTC)
    if isinstance(now,str):
        now = parse_time(now)
    need(source in SOURCES and type(target) is int and 1<=target<=160, "REPORT_SCOPE")
    need(previous is None or previous.get("version")==1, "REPORT_VERSION")
    old = previous or {}
    need(not old or old.get("source")==source, "REPORT_INVENTORY_CHANGED")
    inp = payload["monitor_input"]
    limits = monitor.thresholds(inp.get("thresholds",{}))
    # No input feedback, attempt claims, sender or external observation calls.
    policy = human_notify.evaluate(project, {"monitor_input":inp}, old.get("policy"),
                                   now=now, trusted_signals=signals, local_host=source=="local")
    m = policy["metrics"]
    q = Queue(monitor.Snapshot(project,inp["snapshot"]),local_host=source=="local") if m["snapshot_status"]=="verified" else None
    runtime = monitor.runtime_view(project,inp.get("runtime"),now,limits)
    matched, uncertainty = execution(q,runtime,now,limits)
    count = len(matched) if matched is not None else None
    samples, baseline = refill(old.get("baseline"),runtime,matched,target,source,limits["runtime_fresh_s"])
    drafts, seen = decisions(policy,old.get("issued",{}))
    checks = check_outputs(payload.get("checks"),q,now,limits["snapshot_fresh_s"])
    waits, free = waiting(q,m) if q else (None,None)
    causes = Counter(w["reason"] for w in waits or [])
    eligible = sum(m["eligible"].get(role,0) for role in PRODUCTION) if q else None
    # Upper bound only. Concurrent claims can add new reservation conflicts.
    slots = min(m["nominal_free_total"], sum(
        min(m["eligible"].get(role,0), free.get(role,0), m["nominal_free_by_role"].get(role,0),
            m["flow"]["research_backlog"]["headroom"] if role=="research" else project.total_limit)
        for role in PRODUCTION)) if q else None
    gap = max(0,target-count) if count is not None else None
    retries = []
    if q:
        for r in q.managed.values():
            if r.get("event") in RETRIES or r.get("retry_reason") or r["state"] in ("failed","held"):
                retries.append({k:r.get(k) for k in ("issue","job","state","event","at","seq")} |
                                 {"reason":r.get("reason") or r.get("retry_reason"),"retry_reason":r.get("retry_reason")})
        for r in q.inspections.values():
            if r["state"]=="held":
                retries.append({k:r.get(k) for k in ("issue","job","state","event","at","seq","reason")})
    observed_times = [{"job":k, "role":a["role"], "state":a["state"],
                       "started_at":a.get("started_at"), "ended_at":a.get("ended_at")}
                      for k,a in runtime["records"].items()]
    flags = []
    if uncertainty:
        flags.append(uncertainty)
    if q and target>min(project.total_limit,sum(project.capacity[r] for r in PRODUCTION if r in project.roles)):
        flags.append("target_above_capacity")
    if gap and any(m["durable_assigned"].get(role,0) for role in PRODUCTION):
        flags.append("assigned_awaiting_start")
    if runtime["mode"] in monitor.WAIT_MODES:
        flags.append(runtime["mode"])
    elif gap and eligible==0:
        flags.append("no_eligible_production_work")
    elif gap and eligible<gap:
        flags.append("eligible_production_shortfall")
    if gap and slots<min(eligible,gap):
        flags.append("available_slots_limited")
    if (checks["storage"] or {}).get("status")=="insufficient":
        flags.append("insufficient_storage")
    if any(s in ("mismatch","missing") for s in checks["patches"].values()):
        flags.append("artifact_error")
    def show(v):
        return str(v) if v is not None else "不明"
    delays = [{"code":a["code"],"subject":a["subject"],"since":a["first_seen"]}
              for a in policy["state"]["monitor"]["alerts"].values() if a["verified"]]
    line = (f"{source} 制作稼働 {show(count)}件、目標 {target}件。台帳実行中 "
            f"{show(sum(m['durable_running'].values()) if q else None)}件、適格制作票 {show(eligible)}件。"
            f"追加可能枠の上限 {show(slots)}件、予約競合 {show(causes['reservation_conflict'] if q else None)}件。"
            f"診断 {len(delays)}件、担当未登録待ち {show(causes['route_unregistered'] if q else None)}件。"
            f"判断依頼の新規候補 {len(drafts)}件。")
    if "insufficient_storage" in flags:
        line += "空き容量が不足しています。"
    if "artifact_error" in flags:
        line += "成果物に欠落または不一致があります。"
    public = dict(at=fmt(now),project=project.identity,ref=m.get("ref"),seq=m.get("seq"),summary_ja=line,
                  read_only_workflow=True, launches_llm=False, sends_messages=False,
                  snapshot_status=m["snapshot_status"],inventory=source,inventory_quality=m["execution_quality"],
                  actual_by_role=m["actual_running"] if matched is not None else None,
                  observed_by_role=m["observed_running"],production_running=count,work_running=count if source=="work" else None,
                  target=target,shortfall=gap,eligible_production=eligible,flags=flags,diagnostics=delays,
                  mode=runtime["mode"],mode_reason=runtime.get("mode_reason"),
                  observed_at=runtime.get("observed_at"),execution_times=observed_times,
                  assigned=m["durable_assigned"],ledger_running=m["durable_running"],
                  capacity=m["configured"],total_limit=project.total_limit,queue_status=m.get("queue_status"),
                  inspection_events=m.get("inspection_events"),outbox=m.get("outbox"),
                  eligible=m["eligible"],waiting=waits,reason_counts=dict(causes) if q else None,
                  free_routes=free,additional_slots_upper_bound=slots,blocked=q.blocked if q else None,jobs=m.get("jobs"),
                  reservations=m.get("reservations"),retries=retries if q else None,flow=m.get("flow"),
                  refill=samples,checks=checks,notification_candidates=drafts,ignored_signals=policy["ignored_signals"])
    return public, dict(version=1,source=source,policy=policy["state"],issued=seen,baseline=baseline)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config",required=True)
    p.add_argument("--state",required=True)
    p.add_argument("--inventory",choices=SOURCES,default="replay")
    p.add_argument("--target",type=int,default=7)
    p.add_argument("--signals-dir")
    p.add_argument("--now",help="fixed replay clock")
    args=p.parse_args()
    project=monitor.load(args.config)
    path=Path(args.state).absolute()
    private_dir(path.parent)
    need(path.name.endswith(".operations.json") and path!=Path(args.config).resolve(),"REPORT_STATE_PATH")
    payload=json.load(sys.stdin,object_pairs_hook=unique)
    lock=path.with_suffix(".json.lock")
    if lock.exists():
        safe_regular(lock)
    with os.fdopen(os.open(lock,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600),"a+b") as handle:
        fcntl.flock(handle,fcntl.LOCK_EX)
        need(os.path.samestat(safe_regular(lock),os.fstat(handle.fileno())),"REPORT_LOCK")
        old=json.loads(read_private(path,limit=100_000_000),object_pairs_hook=unique) if path.exists() else None
        try:
            signals=read_envelope(args.signals_dir)
            error=False
        except (OSError,ValueError,KeyError,TypeError):
            signals=None
            error=True
        out,state=report(project,payload,old,source=args.inventory,target=args.target,now=args.now,signals=signals)
        if error:
            out["ignored_signals"].append("signal_adapter_unavailable")
        human_notify.atomic(path,state)
    print(data(out).decode())


if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError) as exc:
        print(data(dict(error=str(exc)[:200],sends_messages=False,launches_llm=False,notification_candidates=[])).decode())
        sys.exit(2)
