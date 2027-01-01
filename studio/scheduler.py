"""Experimental serial admission. The producer admits one active assignment per project."""
from .api import need

MODEL_LANE = {"worker", "review"}


def research_load(project, ready, inflight):
    used = ready + inflight
    return {"ready": ready, "inflight": inflight, "used": used,
            "limit": project.ready_backlog, "headroom": max(0, project.ready_backlog - used)}


def admit(project, options, active_rows, ready_count, role=None):
    """Only the first eligible ticket may be claimed; no overlapping lanes."""
    active = list(active_rows)
    need(len(active) <= 1, "SERIAL_DRAIN_REQUIRED")
    if active or project.total_limit < 1:
        return []
    eligible = []
    for o in options:
        kind = o["role"]
        if role is not None and kind != role:
            continue
        if project.capacity.get(kind,0) < 1:
            continue
        # Keep the configured limits on permitted work types, not parallel slots.
        if kind == "research" and not research_load(project, ready_count, 0)["headroom"]:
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
    return int(project.total_limit > 0 and any(project.capacity.values()))
