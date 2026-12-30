"""Deterministic role admission for full-model pipelines; no I/O or project special cases."""
from collections import Counter

from .api import need

MODEL_LANE = {"worker", "review"}


def research_load(project, ready, inflight):
    used = ready + inflight
    return {"ready": ready, "inflight": inflight, "used": used,
            "limit": project.ready_backlog, "headroom": max(0, project.ready_backlog - used)}


def admit(project, options, active_rows, ready_count, role=None):
    """Ranked options already exclude held/assigned rows and invalid input.

    A review consumes the same model lane as editing because accepting a full
    candidate advances the only baseline. Research is read-only and may overlap.
    Pending ready plans and all in-flight research count toward the backlog.
    """
    active = list(active_rows)
    counts = Counter(r["role"] for r in active)
    need(all(counts[k] <= project.capacity[k] for k in counts), "ROLE_CAPACITY")
    need(len(active) <= project.total_limit, "TOTAL_CAPACITY")
    if not project.component:
        need(sum(counts[k] for k in MODEL_LANE) <= 1, "MODEL_LANE_CONFLICT")
    if len(active) >= project.total_limit:
        return []
    eligible = []
    for o in options:
        kind = o["role"]
        if role is not None and kind != role:
            continue
        if counts[kind] >= project.capacity[kind]:
            continue
        if not project.component and kind in MODEL_LANE and any(counts[k] for k in MODEL_LANE):
            continue
        if kind == "research" and not research_load(project, ready_count, counts["research"])["headroom"]:
            continue
        eligible.append(o)
    # Operator order affects research slots only, after admission. Never promote
    # a blocked ticket or displace a different role. Keep ordinary ties stable.
    order = getattr(project, "cfg", {}).get("research_order_v1", [])
    if order:
        rank = {n:i for i,n in enumerate(order)}
        studies = iter(sorted((o for o in eligible if o["role"] == "research"),
                              key=lambda o:rank.get(o["issue"],len(rank))))
        eligible = [next(studies) if o["role"] == "research" else o for o in eligible]
    return eligible


def max_effective(project):
    if getattr(project,"cfg",{}).get("research_intake_v1"):
        return min(project.total_limit, sum(v for k,v in project.capacity.items() if k != "screen"))
    return min(project.total_limit, sum(project.capacity.values()) if project.component else sum(project.capacity[k] for k in project.roles if k not in MODEL_LANE) + 1)
