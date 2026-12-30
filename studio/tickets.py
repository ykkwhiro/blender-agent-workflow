"""Read-only four-stage view of the validated ticket queue and ledger."""

WORK_STAGES = ("issue", "research", "plan", "edit")


def stage(option):
    """Only a validated study can make the next research assignment a plan."""
    role = option.get("role")
    if role == "inspection":
        return "issue"
    if role == "research":
        return "plan" if option.get("task") == "plan" else "research"
    if role == "worker" and not option.get("planning"):
        return "edit"
    return None  # Internal checks and legacy direct planning are not ticket work.


def assigned_stage(row):
    """A planning claim carries the study it consumed, not the option's task."""
    if row.get("role") == "research":
        return "plan" if row.get("study") and not row.get("study_only") else "research"
    return stage(row)


def _issue(q, n, option):
    row = q.rows.get(n, {})
    state = row.get("state")
    if state in ("assigned", "running"):
        return assigned_stage(row), state
    if q.pending_promotion and n == q.pending_promotion["issue"]:
        return None, "blocked"
    if state == "reviewed":
        return None, "completed"
    if state == "duplicate":
        return None, "duplicate"
    if q.issues[n]["state"] == "closed":
        return None, "closed"
    if state in ("held", "failed"):
        return assigned_stage(row), state
    if state == "review_wait":
        return None, "review" if option else "blocked"
    if option:
        # Revalidation can demote a previously studied or ready ticket.
        return stage(option), "waiting"
    reason = q.blocked.get(n)
    if reason == "needs_triage":
        return "issue", "blocked"
    return ("edit" if state == "ready" else "research"), (
        "held" if reason == "external_hold" else "blocked"
    )


def describe(q):
    """Show ticket progress, never permissions. Waiting includes capacity waits."""
    options = {o["issue"]: o for o in q.options}
    result = {}
    for n in q.issues:
        if n not in q.outbox_hidden:
            work, status = _issue(q, n, options.get(n))
            result[n] = {"stage": work, "status": status}
    for row in q.inspections.values():
        if q.pending_promotion and row["basis"] == q.pending_promotion["candidate"]:
            continue
        n = row["issue"]
        status = row["state"]
        if status == "waiting" and n not in options:
            status = "blocked"
        elif status == "complete":
            status = "completed"
        result[n] = {"stage": "issue", "status": status}
    return result


class Selection:
    """One requested ticket, bound to the original inputs and registered worker."""

    def __init__(self, q, option, route):
        from .api import data, sha
        self.option = dict(option)
        self.route = dict(route)
        self.inputs = sha(data(q.issues))

    def bind(self, q):
        """Narrow a fresh scheduler snapshot. Never add work or grant a route."""
        from .api import data, sha
        if (self.route not in q.work_routes or self.route["mode"] != "native"
                or self.option not in q.eligible or sha(data(q.issues)) != self.inputs):
            return False
        q.work_routes = [self.route]
        q.eligible = [o for o in q.eligible if o == self.option]
        return True
