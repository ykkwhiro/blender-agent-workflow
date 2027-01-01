"""Locate a single model-specific inspection. Work creates findings directly."""
from urllib.parse import urlencode
from studio.api import need
from .transition import labels, state, last

TAG = "kind:inspection"
TITLE = "Overall inspection"


def validate(row, base):
    need(TAG in labels(row) and row["body"].strip() == base["model_sha256"],
         "INSPECTION_BASIS_CHANGED")


def accept(packet, answer, limit):
    ids = answer.get("created_issues")
    need(set(answer) == {"created_issues"} and type(ids) is list and len(ids) <= limit
         and all(type(n) is int and n > 0 and n != packet["issue"] for n in ids)
         and len(ids) == len(set(ids)), "FINDINGS")
    return dict(verdict="inspected", model_sha256=packet["basis"]["model_sha256"], created_issues=ids)


def step(flow):
    base = flow.current()["basis"]
    model = base["model_sha256"]
    page = 1
    while True:
        query = urlencode(dict(state="all", labels=TAG, sort="created", direction="desc",
                               per_page=1, page=page))
        rows = flow.client.api("issues?" + query)
        need(type(rows) is list and len(rows) <= 1, "INSPECTION_FILTER")
        if not rows:
            break
        row = rows[0]
        need(TAG in labels(row), "INSPECTION_FILTER")
        if "pull_request" not in row and row["body"].strip() == model:
            if state(row)[0] == "completed" and row["state"] == "closed":
                work = last(flow.auth.target(row["number"])[2], "work")
                need(work and work["result"]["role"] == "inspection" and
                     work["result"]["result"]["model_sha256"] == model, "INSPECTION_UNCONFIRMED")
                return dict(status="idle")
            return dict(status="inspection_blocked", issue=row["number"])
        page += 1
    if flow.role != "inspection":
        return flow.route("inspection")
    flow.client.model.verify_source(flow.client.api, base)
    # The same Work posts the ticket. Re-query before creation after any uncertain POST.
    return dict(status="create_inspection", title=TITLE, body=model,
                labels=[TAG, "workflow:inspection-ready", "priority:medium"])
