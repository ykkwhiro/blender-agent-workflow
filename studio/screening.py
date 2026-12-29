"""Replayable intake routing. Comparisons are data; no inference during replay."""

from difflib import SequenceMatcher
from unicodedata import normalize
from .api import data, need, sha
from .intake import text

MODEL = "external"
OPEN = {
    "ready",
    "assigned",
    "editing",
    "waiting",
    "needs_refresh",
    "submitted",
    "review",
    "approved",
    "research_wait",
    "researching",
}
CLOSED = {"merged", "resolved"}


def norm(s):
    return " ".join(normalize("NFKC", s).casefold().split())


def describe(r):
    return dict(
        id=r["id"],
        title=r["title"],
        problem=r.get("problem", r["title"]),
        area=r.get("area", r.get("unit", "")),
        condition=r.get("condition", ""),
        state=r["state"],
    )


def key(row):
    return tuple(norm(row[n]) for n in ("problem", "area", "condition"))


def compare(g, r):
    this = describe(r)
    corpus = [describe(c) for c in [*g.legacy, *g.rows.values()] if c["id"] != r["id"]]

    def score(c):
        a, b = key(this), key(c)
        # Ranking only. No threshold deletes or automatically combines an issue.
        return sum(
            SequenceMatcher(None, x[:300], y[:300], autojunk=False).ratio()
            for x, y in zip(a, b)
            if x and y
        )

    corpus.sort(key=lambda c: (-score(c), c["id"]))
    return dict(model=MODEL, snapshot=sha(data([this, corpus])), issue=this, candidates=corpus)


def route(g, r, kind, target, why, source, actor):
    need(r["state"] == "discovered", "ALREADY_SCREENED")
    need(kind in ("same", "different", "uncertain"), "INVALID_VERDICT")
    other = next((x for x in [*g.legacy, *g.rows.values()] if x["id"] == target), None)
    if kind == "different":
        need(target is None, "UNEXPECTED_TARGET")
    elif kind == "same" or target is not None:
        need(
            other is not None
            and target != r["id"]
            and other["state"] not in ("discovered", "duplicate"),
            "INVALID_TARGET",
        )
    result = {"different": "new", "uncertain": "suspected_duplicate"}.get(kind)
    if kind == "same":
        if other["state"] in CLOSED:
            result = "recurrence"
        elif target in g.rows and other["state"] in OPEN:
            result = "duplicate"
        else:
            result = "suspected_duplicate"
    r.update(
        match=result,
        related=target,
        comparison=dict(reason=text(why), source=source, actor=actor),
        state="research_wait",
    )
    if result == "duplicate":
        other.setdefault("evidence", []).append(
            {k: r[k] for k in ("id", "problem", "reference", "area", "condition") if k in r}
        )
        r.update(state="duplicate", duplicate_of=target)


def exact(g, r):
    signature = key(describe(r))
    matches = [
        c
        for c in [*g.legacy, *g.rows.values()]
        if c["id"] != r["id"]
        and c["state"] not in ("discovered", "duplicate")
        and key(describe(c)) == signature
    ]
    active = [c for c in matches if c["state"] in OPEN]
    if len(active) == 1 or (not active and len(matches) == 1):
        route(
            g,
            r,
            "same",
            (active or matches)[0]["id"],
            "症状・部位・条件の正規化一致",
            "exact",
            None,
        )
    elif matches:
        route(g, r, "uncertain", None, "一致する候補が複数あり要確認", "exact", None)
        r["possible_matches"] = [x["id"] for x in matches]


def first(g):
    return min(
        (r for r in g.rows.values() if r["state"] == "discovered"),
        key=lambda r: r["queued"],
        default=None,
    )


def adjudicate(g, e):
    r = first(g)
    need(r and r["id"] == e["ticket"], "SCREEN_ORDER")
    x = e["input"]
    need(set(x) == {"snapshot", "verdict", "target", "reason"}, "SCREEN_FIELDS")
    need(x["snapshot"] == compare(g, r)["snapshot"], "STALE_COMPARISON")
    route(g, r, x["verdict"], x["target"], x["reason"], MODEL, e["actor"])
    # A previous discovery may have become a canonical ticket in this step.
    for pending in g.rows.values():
        if pending["state"] == "discovered":
            exact(g, pending)


def next_for(g, actor):
    rows = [
        r for r in g.rows.values() if r["state"] == "researching" and r["investigator"] == actor
    ]
    if rows:
        return rows[0]
    return min(
        (
            r
            for r in g.rows.values()
            if r["state"] == "research_wait" and r["inspector"] != actor
        ),
        key=lambda r: (r["priority"], r["queued"]),
        default=None,
    )


def handoff(g, e):
    r = next_for(g, e["actor"])
    need(r and r["id"] == e["ticket"], "RESEARCH_QUEUE")
    if e["cmd"] == "investigate":
        need(r["state"] == "research_wait", "ALREADY_CLAIMED")
        r.update(investigator=e["actor"], state="researching")
        if r.get("attempts"):
            r["research_base"] = g.tip
    else:
        need(r["state"] == "researching", "NOT_RESEARCHER")
        r.pop("investigator")
        r["state"] = "research_wait"
