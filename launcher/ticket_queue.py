"""Select one eligible ticket inside the trusted producer."""
from studio import tickets, work_routes


def accepts(port, route, row):
    stages = getattr(port, "ticket_stages", None)
    return (route["role"] == "review" or stages is None
            or tickets.assigned_stage(row) in stages.get(route["actor"], ()))


def pull_next(host, q, tip, roles, waiting, *, stages=None):
    """Assign in scheduler order without disclosing the pending queue to a worker."""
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
            turns.setdefault(actor, (route, []))[1].append(option)
        if not matched and stage:
            waiting["stage:" + stage] = "waiting_for_stage_worker"

    for route, options in turns.values():
        # The producer alone sees all eligible options. The first selected
        # ticket is pinned at CAS; neither a role nor an adapter picks from a list.
        return host.refill_once(q, tip, roles=[route["role"]],
                                selection=tickets.Selection(q, options[0], route))
    if publishing:
        return host.refill_once(q, tip, roles=())
