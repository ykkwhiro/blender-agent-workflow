"""Give each idle worker a narrow view and one conditional write."""
from studio import tickets, work_routes


def accepts(port, route, row):
    stages = getattr(port, "ticket_stages", None)
    return (route["role"] == "review" or stages is None
            or tickets.assigned_stage(row) in stages.get(route["actor"], ()))


def pull_next(host, q, tip, roles, waiting, *, worker_factory, stages=None, pick=None):
    """Offer a turn in scheduler order. Only the selected worker may claim."""
    publishing = q.outbox_status.get("publishing")
    if publishing and (q.outbox_status.get("posting") or not q.board.get("outbox_prefer_claim")):
        return host.refill_once(q, tip, roles=())
    turns = {}
    for option in q.eligible:
        role = option["role"]
        if role not in roles:
            continue
        stage = tickets.stage(option)
        if stage is None and role != "review":
            continue
        matched = False
        for route in q.work_routes:
            if route["mode"] != "native" or not work_routes.choose(q, option, host.dispatch, only=route):
                continue
            actor = route["actor"]
            allowed = tickets.WORK_STAGES if stages is None else stages.get(actor, ())
            if role != "review" and stage not in allowed:
                continue
            matched = True
            turns.setdefault(actor, (route, allowed, []))[2].append(option)
        if not matched and stage:
            waiting["stage:" + stage] = "waiting_for_stage_worker"

    for actor, (route, allowed, options) in turns.items():
        def take(issue):
            option = next(o for o in options if o["issue"] == issue)
            return host.refill_once(q, tip, roles=[route["role"]],
                                    selection=tickets.Selection(q, option, route))

        if route["role"] == "review":
            # Independent QA stays outside the four business stages.
            return take(options[0]["issue"])
        worker = worker_factory(actor, allowed, pick)
        refs = [dict(issue=o["issue"], stage=tickets.stage(o)) for o in options]
        result = worker.pull(refs, take)
        if result:
            return result
        waiting[actor] = "worker_declined"
    if publishing:
        return host.refill_once(q, tip, roles=())
