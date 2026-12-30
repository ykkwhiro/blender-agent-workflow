"""Read-only workflow metrics. Never authorize work from observations."""
from collections import Counter, defaultdict
from datetime import datetime
from math import ceil

from .scheduler import research_load


def distribution(values):
    values = sorted(values)
    return {"n": len(values), **{
        "p%d_s" % p: values[ceil(p * len(values) / 100) - 1] if values else None
        for p in (50, 95)
    }}


def report(q, history, bad, runtime, now, window_s=3600):
    active = Counter(r["role"] for r in q.active_rows.values())
    backlog = research_load(q.project, q.ready_count, active["research"])
    research = sum(o["role"] == "research" for o in q.options)
    backlog["waiting_candidates"] = research
    backlog["blocked_by_limit"] = research if not backlog["headroom"] else 0
    admitted = {}
    for role in q.project.roles:
        actual = runtime["actual_running"]
        observed = runtime["observed_running"]
        admitted[role] = {
            "limit": q.project.capacity[role], "occupied": active[role],
            "observed": observed[role] if observed is not None else None,
            "actual": actual[role] if actual is not None else None,
        }
    samples = defaultdict(list)
    counters = Counter()
    invalid = 0
    for rows in history.values():
        last = None
        retired = {r["quarantine"]["seq"] for r in rows if r.get("event") == "promotion_quarantine"}
        if getattr(q,"pending_promotion",None):
            retired.add(q.pending_promotion["seq"])
        for row in rows:
            at = datetime.fromisoformat(row["at"])
            event, role = row.get("event"), row.get("role")
            if (now - at).total_seconds() <= window_s:
                if event == "claim":
                    counters["claims"] += 1
                    if role == "worker":
                        counters["worker_claims"] += 1
                        if not row.get("planning") and (q.project.whole(row.get("scope")) or not q.project.component):
                            counters["whole_claims"] += 1
                    if role == "research":
                        counters["research_claims"] += 1
                if event == "worker_prepared":
                    counters["worker_prepared"] += 1
                    if not q.project.component or q.project.whole(row.get("scope")):
                        counters["whole_claims"] += 1
                if event in ("worker_research", "planning_hold", "planning_wait"):
                    counters[event] += 1
                if event in ("fail", "conflict", "stale_comparison", "stale_research"):
                    counters[event] += 1
                if event == "finish" and row.get("seq") not in retired and row.get("state") == "reviewed" and row.get("verdict") == "pass":
                    counters["promotions"] += 1
                if last:
                    dt = (at - datetime.fromisoformat(last["at"])).total_seconds()
                    if dt < 0:
                        invalid += 1
                    elif (event in ("worker_prepared", "worker_research", "planning_hold", "planning_wait")
                          and last.get("planning") and last.get("event") == "start"
                          and last.get("job") == row.get("job")):
                        samples["planning_to_decision"].append(dt)
                    elif event == "claim" and last.get("state") in ("review_wait", "ready", "screened"):
                        samples[last.get("state") + "_to_claim"].append(dt)
                    elif event == "start" and last.get("job") == row.get("job") and last.get("state") == "assigned":
                        samples["assigned_to_start_record"].append(dt)
            last = row
    for actor in runtime["records"].values():
        row = q.active_rows.get(actor["job"])
        if (row and row.get("event") == "start" and actor.get("started_at")
                and actor["role"] == row["role"] and actor["thread"] == row.get("thread")):
            dt = (datetime.fromisoformat(actor["started_at"]) - datetime.fromisoformat(row["at"])).total_seconds()
            if dt >= 0:
                samples["start_record_to_observed_start"].append(dt)
            else:
                invalid += 1
    return {
        "roles": admitted, "research_backlog": backlog,
        "reservation_conflicts_now": sum(reason == "reservation_conflict" for reason in q.blocked.values()),
        "window_s": window_s, "history_excluded": len(bad), "invalid_intervals": invalid,
        "events": {key: counters[key] for key in (
            "claims", "worker_claims", "worker_prepared", "worker_research", "planning_hold", "planning_wait",
            "research_claims", "whole_claims", "promotions",
            "fail", "conflict", "stale_comparison", "stale_research")},
        "timing": {key: distribution(samples[key]) for key in (
            "screened_to_claim", "ready_to_claim", "review_wait_to_claim",
            "assigned_to_start_record", "start_record_to_observed_start", "planning_to_decision")},
    }
