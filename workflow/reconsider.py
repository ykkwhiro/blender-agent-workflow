"""Revisit one held ticket at a time. No secondary work list."""
import json
import sys
from studio.api import data, need, unique
from .transition import last, subject, state, labels


def step(flow):
    auth = flow.auth
    model = flow.current()["basis"]["model_sha256"]
    # Retain only the previous pass in this writer. GitHub remains authoritative.
    previous = flow.held_snapshot
    confirmed = set()
    for item in auth.matches("held"):
        if "kind:inspection" in labels(item):
            continue
        n = str(item["number"])
        if previous and previous[0] == model and n in previous[1]:
            confirmed.add(n)
            continue
        row, notes, history = auth.target(n)
        need(state(row)[0] == "held", "ISSUE_STAGE_CHANGED")
        key = n+"/reconsider/"+model
        done = next((r for r in history if r.get("operation") == key), None)
        if done:
            # A lost PATCH before starting research can be resumed, never re-open a later hold.
            if (done["result"]["resume"] and last(history, "claim") == done["result"]["claim"]
                    and last(history, "reconsider") == done):
                auth.set_stage(n, "held", "research-ready")
                return dict(status="finished", issue=n, stage="research-ready")
            confirmed.add(n)
            continue
        if flow.role != "inspection":
            return flow.route("inspection")
        version = subject(row, notes)
        print(data(dict(status="reconsider", issue=n, model_sha256=model)).decode(), flush=True)
        line = sys.stdin.readline()
        if not line:
            return dict(status="pending_reconsider", issue=n)
        reply = json.loads(line, object_pairs_hook=unique)
        need(reply.get("issue") == n and reply.get("model_sha256") == model and
             type(reply.get("resume")) is bool, "RECONSIDER_REPLY")
        flow.check()
        current, comments, fresh = auth.target(n)
        need(state(current)[0] == "held" and subject(current, comments) == version and
             history == fresh and flow.current()["basis"]["model_sha256"] == model, "RECONSIDER_CHANGED")
        auth.record(n, "reconsider", key, dict(actor=flow.actor, model_sha256=model,
                    resume=reply["resume"], claim=last(history, "claim")), records=fresh)
        if reply["resume"]:
            auth.set_stage(n, "held", "research-ready")
            return dict(status="finished", issue=n, stage="research-ready")
        confirmed.add(n)
        if flow.args.once:
            return dict(status="finished", issue=n, stage="held")
    flow.held_snapshot = model, confirmed
    return None
