"""Operational Work registrations. A route is never evidence of delivery."""
import re
from collections import Counter

from . import durable, tickets, hold_retry
from .api import data, need, sha


def formats(role):
    return {"input": role+".job.v1", "output": role+".finish.v1"}


def binding(route):
    # No destination is copied into an Issue. Keep resource identities separate
    # from the exact registration so a reassignment cannot double-book them.
    return {"registration": sha(data(route)), "actor": sha(data(route["actor"])),
            "thread": sha(data(route["thread"]))}


def bound(value):
    return (type(value) is dict and set(value)=={"registration","actor","thread"}
            and all(durable.digest(v) for v in value.values()))


def local_actor(project, route):
    """Only an explicitly named native slot may run a local role command."""
    roster = project.cfg.get("local_host_actors_v1")
    return (type(roster) is dict and route["mode"] == "native"
            and roster.get(route["actor"]) == route["role"])


def available(q, *, exclude=None):
    raw = q.project.cfg.get("work_routes_v1")
    if type(raw) is not dict or not raw or len(raw)>192:
        return []
    endpoints = durable.endpoints(q.project)
    reserved = set(endpoints) | set(durable.records(q))
    reserved.update(e["thread"] for e in endpoints.values())
    reserved.update(r["endpoint"] for r in durable.records(q).values())
    free = {r["actor"] for r in durable.status(q)["endpoints"] if r["available"]}
    # pinned() may resolve an already occupied endpoint belonging to precisely
    # this running job. It must never appear free to admit() or another job.
    if exclude is not None:
        active = q.active_rows.get(exclude)
        attempt = durable.row_for_job(q, exclude)
        if attempt and active and active["state"]=="running":
            actor = attempt["actor"]
            entry = endpoints.get(actor)
            if (entry and entry["enabled"] and entry["thread"]==attempt["endpoint"]
                    and entry["role"]==active["role"]==attempt["role"]
                    and active["thread"]==actor and attempt["project"]==q.project.identity):
                free.add(actor)
    busy = set()
    for job, row in q.active_rows.items():
        if job == exclude:
            continue
        if row.get("thread"):
            busy.add(sha(data(row["thread"])))
        pin = row.get("work_route")
        if bound(pin):
            busy.update((pin["actor"], pin["thread"]))
    counts = Counter(e["thread"] for e in raw.values() if type(e) is dict
                     and type(e.get("thread")) is str and e.get("enabled") is True)
    result = []
    for actor, e in raw.items():
        if type(e) is dict and "stages" in e:
            stages = e["stages"]
            if (not q.project.cfg.get("research_intake_v1") or e.get("mode") != "native"
                    or e.get("role") != "research" or type(stages) is not list or not stages
                    or not all(s in ("research", "plan") for s in stages)
                    or len(stages) != len(set(stages))):
                continue
        if not (type(actor) is str and re.fullmatch(r"[A-Za-z0-9_.:-]{1,125}",actor)
                and actor!="inspection" and type(e) is dict
                and set(e)-{"stages"}=={"project","role","mode","thread","input","output","enabled"}
                and e["project"]==q.project.identity and e["role"] in q.project.roles
                and e["enabled"] is True and durable.ident(e["thread"])
                and counts[e["thread"]]==1 and all(e[k]==v for k,v in formats(e["role"]).items())):
            continue
        if e["mode"]=="durable":
            entry = endpoints.get(actor)
            if not (actor in free and entry and entry["role"]==e["role"] and entry["thread"]==e["thread"]):
                continue
        elif e["mode"]=="native":
            if actor!=e["thread"] or actor in reserved or actor.startswith("durable-"):
                continue
        else:
            continue
        route = dict(e, actor=actor)
        if getattr(q, "local_host", False) and not local_actor(q.project, route):
            continue
        pin = binding(route)
        if busy.isdisjoint((pin["actor"],pin["thread"])):
            result.append(route)
    return sorted(result,key=lambda r:(r["mode"]!="durable",r["actor"]))


def choose(q, option, policy=None, *, only=None):
    row = q.rows.get(option["issue"], {})
    role = option["role"]
    excluded = {row.get(k) for k in ("worker","researcher","screen_actor","planned_by")} if role=="review" else set()
    if role=="research":
        if option.get("task")=="plan":
            excluded.add(row.get("researcher"))
        from .research_intake import source
        excluded.update((None if source(row) else row.get("screen_actor"),row.get("planned_by")))
    if role=="worker":
        excluded.update((row.get("screen_actor"),row.get("researcher")))
        if row.get("study"):
            excluded.add(row.get("planned_by"))
    for route in q.work_routes:
        if only is not None and route != only:
            continue
        if "stages" in route and tickets.stage(option) not in route["stages"]:
            continue
        if hold_retry.bound(row,next_role=role) and (route["mode"]!="native" or getattr(q,"local_host",False)):
            continue
        if route["role"]!=role or route["actor"] in excluded or route["thread"] in excluded:
            continue
        if policy is not None:
            if route["mode"]=="native" and role not in policy["native_roles"]:
                continue
            if route["mode"]=="durable" and route["actor"] not in policy["durable_actors"]:
                continue
        return route
    return None


def admit(q):
    q.work_routes = available(q)
    q.route_waiting = []
    eligible = []
    for option in q.eligible:
        if choose(q,option):
            eligible.append(option)
        else:
            q.route_waiting.append({k:option[k] for k in ("issue","role","event") if k in option})
    q.eligible = eligible


def restrict(q, policy):
    """Take the ranked subsequence eligible for this producer, including at CAS."""
    q._work_policy = policy
    q.eligible = [o for o in q.eligible if choose(q,o,policy)]


def pinned(q, row):
    for route in available(q,exclude=row["job"]):
        if route["role"]==row["role"] and row.get("work_route")==binding(route):
            return route
    raise ValueError("WORK_ROUTE_CHANGED_OR_MISSING")


def check(q, cmd, x):
    if cmd not in ("start","resume","quality-ready") and not (
            cmd == "quality-render" and getattr(q, "local_host", False)):
        return
    row = q.active_rows.get(x.get("job"))
    if not row or row["state"]!="assigned":
        return
    route = pinned(q,row)
    if cmd=="start":
        need(x.get("thread")==route["actor"] and
             (route["mode"]=="durable")==bool(getattr(q,"_durable_pending",None)),
             "WORK_ROUTE_MISMATCH")
    # Resolve against the original active key, before resume rotates the job ID.
    return route
