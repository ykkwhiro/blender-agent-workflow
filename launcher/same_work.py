"""Explicit, serial ticket work inside one already-running, trusted local Work.

No provider calls. The sole producer keeps the authority and exchanges only a
staged job and a bound answer over private stdin/stdout. EOF never proves stop.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import sys

from launcher.event_host import EventHost
from launcher.ticket_context import result
from launcher.ticket_queue import pull_next
from launcher.ticket_worker import TicketWorker
from studio import completion, hold_retry, tickets, work_routes
from studio.api import data, digest, need, sha, unique
from studio.producer_session import ProducerSession
from studio.project import load


def send(record):
    print(data(record).decode(), flush=True)


def run(host, actor, stage, workspace, reserve, exchange):
    """One registered stage per invocation. Never act as the independent reviewer."""
    role, = host.dispatch["native_roles"]
    count = 0
    while True:
        host._clear()
        q, tip = host.snapshot()
        need(q.project.cfg.get("research_intake_v1") and q.project.component, "TICKET_MODE_REQUIRED")
        route = next((r for r in q.work_routes if r["actor"] == actor), None)
        if not route:
            return dict(status="route_unavailable", completed=count)
        need(route["role"] == role and work_routes.local_actor(q.project, route)
             and stage in route.get("stages", tickets.WORK_STAGES), "LOCAL_STAGE_NOT_REGISTERED")
        if q.outbox_status.get("publishing"):
            return dict(status="publication_pending", completed=count)
        # Never claim a model-bound retry, even if another worker could take it.
        q.eligible = [o for o in q.eligible if tickets.stage(o) == stage and
                      not hold_retry.bound(q.rows.get(o["issue"], {}),next_role=o["role"])]
        step = pull_next(host, q, tip, [role], {}, worker_factory=TicketWorker,
                         stages={actor: [stage]})
        if not step or not step.get("assigned_job") or step.get("reconcile"):
            return dict(status="idle" if not step else step.get("reason","reconcile"), completed=count)
        job = step["assigned_job"]
        q, tip = host.snapshot()
        offer, = [o for o in host._offers(q) if o["job"] == job]

        def check(current):
            row = current.active_rows[job]
            need(work_routes.local_actor(current.project, route)
                 and work_routes.pinned(current,row) == route and tickets.assigned_stage(row) == stage
                 and not hold_retry.bound(row) and hold_retry.qa_current(current,row)
                 and row["basis"] == current.basis, "ASSIGNMENT_CHANGED")

        check(q)
        need(offer["status"] == "awaiting_explicit_start", "START_NOT_ALLOWED")
        packet = host.admit(offer, never_dispatched=True)
        if packet["status"] != "ready":
            return dict(status="needs_input", job=job, completed=count)
        start = host.start_offer(offer, tip, check)
        if start.get("run") is not True:
            return dict(status="start_declined", job=job, completed=count)
        staged = host.stage_ticket(start, workspace, reserve_bytes=reserve)
        if staged["status"] != "ready":
            return dict(status="awaiting_confirmed_stop", job=job, completed=count)
        packet, folder = staged["packet"], staged["folder"]
        q, _ = host.snapshot()
        check(q)
        contract = completion.native_contract(q, job)
        need(contract["thread"] == actor and contract["role"] == role, "ACTOR_CHANGED")
        request = dict(job=job, stage=stage, folder=str(folder), context_sha256=packet["context_sha256"])
        answer = exchange(request)
        if answer is None:
            return dict(status="awaiting_confirmed_stop", job=job, completed=count)
        need(type(answer) is dict and set(answer) == {"job","context_sha256","answer"}
             and answer["job"] == job and answer["context_sha256"] == request["context_sha256"]
             and digest(folder/"context.json") == request["context_sha256"], "TICKET_RESULT_CHANGED")
        action, payload = result(start, packet, answer["answer"])
        need(action == "finish" or (stage == "edit" and action == "fail"),
             "COMPLETE_TICKET_ANSWER_REQUIRED")
        host._clear()
        _, tip = host.snapshot()
        key = (host.project, "local-finish-" + job)

        def fence():
            host.db.execute("INSERT INTO events VALUES (?,?,?,NULL)", (*key,sha(data(answer))))

        def verify(current):
            check(current)
            need(completion.native_contract(current, job) == contract, "STALE_START")
            current.store.before_commit = fence

        # ProducerSession rechecks the exact ref, board and config at CAS and
        # verifies the owner receipt. Uncertain writes leave the existing fence.
        done = host.session._one(action, payload | dict(job=job, thread=actor),
                                 expected=tip, precheck=verify)
        need(done.get("poll") is True and not done.get("run") and not done.get("launch"),
             "FINISH_UNCONFIRMED")
        post = host.session.last_tip(q.project)
        ack = dict(status="finished", job=job, state=done["state"], seq=done["seq"],
                   expected_sha=tip[1], revision=post[1], actual_model=None, model_verified=False)
        if action == "fail":
            need(done["state"] == "failed" and done.get("released") is True, "EDIT_STOP_UNCONFIRMED")
            ack.update(released=True)
        host.db.execute("UPDATE events SET result=? WHERE project=? AND id=?", (data(ack).decode(), *key))
        count += 1
        send(ack)


def exchange(request, lock):
    send(dict(status="ticket", **request))
    # Only serialize producer actions, never hold the writer during reasoning.
    fcntl.flock(lock,fcntl.LOCK_UN)
    try:
        line = sys.stdin.readline()
    finally:
        fcntl.flock(lock,fcntl.LOCK_EX)
    return json.loads(line, object_pairs_hook=unique) if line else None


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--same-work", action="store_true", required=True)
    p.add_argument("--live", action="store_true", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--actor", required=True)
    p.add_argument("--stage", choices=tickets.WORK_STAGES, required=True)
    p.add_argument("--journal", required=True)
    p.add_argument("--workspace", type=Path, required=True)
    p.add_argument("--reserve-bytes", type=int, default=0)
    a = p.parse_args()
    need(a.workspace.is_absolute() and a.workspace.is_dir() and a.reserve_bytes >= 0, "WORK_SPACE")
    project = load(a.config)
    role = {"issue":"inspection","research":"research","plan":"research","edit":"worker"}[a.stage]
    policy = dict(native_roles=[role], durable_actors=[], max_steps=1, allow_review_pass=False)
    with os.fdopen(os.open(a.journal,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600),"r+b") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        host = EventHost(ProducerSession(a.config,True), project.identity, policy, a.journal, defer_refill=True)
        try:
            send(run(host,a.actor,a.stage,a.workspace,a.reserve_bytes,lambda r: exchange(r,lock)))
        finally:
            host.close()


if __name__ == "__main__":
    main()
