"""Native Work execution, receipt validation and availability observations."""
from datetime import datetime, UTC
import json

from studio import durable, hold_retry, monitor, operations
from studio.api import data, need, sha


class WorkRuntime:
    def __init__(self, host, port, waiting):
        self.host = host
        self.port = port
        self.waiting = waiting

    def open_context(self, actor, job):
        """Require a new, empty provider session. A stable actor is not a conversation."""
        open_fresh = getattr(self.port, "open_fresh_context", None)
        if not callable(open_fresh):
            return None
        try:
            receipt = open_fresh(self.host.project, actor, job)
        except (TimeoutError, ConnectionError):
            return None
        if (type(receipt) is not dict or receipt.get("fresh") is not True
                or receipt.get("job") != job or not durable.ident(receipt.get("context_id"))
                or receipt["context_id"] == actor):
            return None
        # Keep only one-way fingerprints. A restart must not enable reuse.
        db = self.host.db
        db.execute("CREATE TABLE IF NOT EXISTS contexts(digest TEXT PRIMARY KEY, job TEXT NOT NULL)")
        fingerprint = sha(data(receipt["context_id"]))
        db.execute("INSERT OR IGNORE INTO contexts VALUES (?,?)", (fingerprint, job))
        owner, = db.execute("SELECT job FROM contexts WHERE digest=?", (fingerprint,)).fetchone()
        return receipt["context_id"] if owner == job else None

    def model_available(self):
        supports = getattr(self.port,"supports_model",None)
        try:
            return callable(supports) and supports(hold_retry.MODEL) is True
        except (TimeoutError,ConnectionError):
            return False

    def launch_record(self,job):
        row=self.host.db.execute("SELECT result FROM events WHERE project=? AND id=?",
                                 (self.host.project,"launch-"+job)).fetchone()
        return json.loads(row[0]) if row else {}

    def read(self, key):
        # Only accept official, job-bound observations. Never synthesize a
        # terminal receipt from an answer, elapsed time or missing process.
        if key["role"] not in self.host.dispatch["native_roles"]:
            return None
        body = self.port.read_result(dict(key))
        if body is not None:
            need(body["kind"] == "native", "WORK_NATIVE_REQUIRED")
        if key.get("model"):
            job=key["job"]
            launch=self.launch_record(job)
            if body is None:
                if not launch.get("confirmed"):
                    self.waiting[job]=launch.get("status","delivery_unknown")
            else:
                terminal=body["terminal"]
                if (terminal.get("actual_model")!=key["model"] or launch.get("status")=="model_mismatch"
                        or launch.get("turn") and launch["turn"]!=terminal.get("turn")):
                    self.waiting[job]="model_or_turn_mismatch"
                    return None
        return body

    def approve(self, key, digest):
        if self.port.approved(key,digest) is True:
            return True
        self.waiting[key["job"]] = "operator_approval_required"
        return False

    def launch_window(self, q):
        """Restrict the scheduler using actual Work observations, never grant capacity."""
        try:
            inventory = self.port.inventory()
        except (TimeoutError, ConnectionError):
            return set(), "inventory_unavailable"
        now = datetime.now(UTC)
        limits = monitor.DEFAULT_THRESHOLDS
        view = monitor.runtime_view(q.project, inventory, now, limits)
        if view["quality"] != "confirmed" or view["mode"] != "normal":
            return set(), view["reason"] or view["mode"]
        _, error = operations.execution(q, view, now, limits)
        if error:
            return set(), error
        if not callable(getattr(self.port, "open_fresh_context", None)):
            return set(), "fresh_context_unavailable"
        roles = set(self.host.dispatch["native_roles"])
        actors = view["records"]
        for job, actor in actors.items():
            row = q.active_rows.get(job)
            if row is None and actor["state"] in monitor.TERMINAL:
                continue
            if (not row or row["state"] != "running" or actor["role"] != row["role"]
                    or actor["thread"] and actor["thread"] != row["thread"]):
                return set(), "execution_identity_uncertain"
        for job, row in q.active_rows.items():
            if row["state"] != "running" or row["role"] not in self.host.dispatch["native_roles"]:
                continue
            actor = actors.get(job)
            if actor and actor["state"] in monitor.TERMINAL:
                self.waiting.setdefault(job, "callback_wait")
            elif not actor or actor["state"] == "starting" or (
                    hold_retry.request(row) and job in self.waiting):
                # A missing turn is never evidence of non-delivery. Don't
                # dispatch this job again or build up more starts in its lane.
                roles.discard(row["role"])
                self.waiting.setdefault(job, "starting" if actor else "start_unconfirmed")
            elif self.waiting.get(job) in ("starting", "start_unconfirmed"):
                self.waiting.pop(job, None)
        return roles, None

    def dispatch(self, contract, route, staged, start, packet, model, *, context_id):
        h, port = self.host, self.port
        job = contract["job"]
        need(durable.ident(context_id), "FRESH_CONTEXT_REQUIRED")
        # Trusted adapter retains binding and grants. Only folder goes to the role.
        try:
            receipt = port.dispatch_once(contract,route,staged["folder"],start,packet,context_id=context_id,
                                         **({"model":model} if model else {}))
        except (TimeoutError,ConnectionError):
            receipt = None
        if not (type(receipt) is dict and receipt.get("contract")==contract and
                durable.ident(receipt.get("turn")) and receipt.get("context_id")==context_id):
            return "delivery_unknown"
        if not model:
            return "dispatch_acknowledged"
        actual=receipt.get("actual_model")
        confirmed=receipt.get("started") is True and actual==model
        status=("start_confirmed" if confirmed else "model_mismatch" if actual and actual!=model
                else "awaiting_start_confirmation")
        # Store only host observations in the existing private recovery journal.
        record=dict(turn=receipt["turn"],confirmed=confirmed,status=status,
                    actual_model=actual if durable.ident(actual) else None)
        h.db.execute("INSERT INTO events VALUES (?,?,?,?)",
                     (h.project,"launch-"+job,sha(data(contract)),data(record).decode()))
        return status
