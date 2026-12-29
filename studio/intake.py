"""Inspection and research append to one row. Worker assignment never takes an edit lock."""

import re
from .api import need


def text(v):
    need(type(v) == str and 0 < len(v.strip()) <= 4096, "TEXT_REQUIRED")
    return v.strip()


def ingest(g, e):
    tid = e["ticket"]
    need(re.fullmatch(getattr(g, "ticket_pattern", r"EDIT-[A-Za-z0-9_-]{1,60}"), tid), "ID")
    x = e["input"]
    need(type(x) == dict, "INPUT")
    if e["cmd"] == "discover":
        need(
            tid not in g.rows and all(t["id"] != tid for t in g.legacy), "DUPLICATE_OR_RETIRED"
        )
        need(
            {"problem", "reference"}
            <= x.keys()
            <= {"problem", "reference", "priority", "title", "area", "condition"},
            "DISCOVERY_FIELDS",
        )
        p = x.get("priority", 2)
        need(type(p) == int and p in getattr(g, "priority_ranks", (1, 2, 3)), "PRIORITY")
        problem, ref = text(x["problem"]), text(x["reference"])
        g.rows[tid] = dict(
            id=tid,
            title=text(x.get("title", problem)),
            priority=p,
            problem=problem,
            reference=ref,
            inspector=e["actor"],
            queued=g.seq,
            state="discovered",
            owner=None,
            scope={},
            slot=None,
            manual=True,
            resources=[],
            blocked_by=[],
        )
        for k in ("area", "condition"):
            if k in x:
                g.rows[tid][k] = text(x[k])
    else:
        r = g.rows.get(tid)
        need(
            r and r["state"] == ("researching" if e.get("screened") else "discovered"),
            "DISCOVERY_REQUIRED",
        )
        need(
            {"reference", "method"} <= x.keys() <= {"reference", "method", "priority"},
            "RESEARCH_FIELDS",
        )
        p = x.get("priority", r["priority"])
        need(type(p) == int and p in getattr(g, "priority_ranks", (1, 2, 3)), "PRIORITY")
        r.update(
            researcher=e["actor"],
            research_reference=text(x["reference"]),
            method=text(x["method"]),
            priority=p,
            state="ready",
        )

