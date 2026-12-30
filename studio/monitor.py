"""Read-only, project-scoped workflow watchdog. No model or queue mutation.

Input: trusted board + complete issue snapshot, optional separately observed
execution adapter, previous monitoring state. Output: JSON evidence/diagnostics
and notification transitions. Does not launch agents or suggest force-release.
"""
from __future__ import annotations

import argparse
import collections
from copy import deepcopy
from datetime import UTC, datetime
import json
import re
import sys
import subprocess

from .api import data, sha, unique
from .dispatch import Queue
from .issue_store import GitHub, decode
from .project import load
from .basis import ModelBasis
from .promotion import effective_basis, unpublished

VERSION = 1
DEFAULT_THRESHOLDS = {
    "snapshot_fresh_s": 180,
    "runtime_fresh_s": 180,
    "dispatch_stall_s": 180,
    "assigned_s": 180,
    "quality_capture_s": 1800,
    "actor_missing_s": 120,
    "callback_s": 120,
    "heartbeat_s": 300,
    "research_s": 1800,
    "inspection_s": 1800,
    "screen_s": 600,
    "worker_s": 3600,
    "review_s": 1200,
    "review_wait_s": 1200,
    "reservation_s": 3600,
    "pending_receipt_s": 180,
    "repeat_terminal_count": 3,
    "repeat_window_s": 86400,
    "reminder_s": 1800,
}
OBSERVED_STATES = {"starting", "running", "succeeded", "failed", "stopped", "unknown"}
TERMINAL = {"succeeded", "failed", "stopped"}
MODES = {"normal", "paused", "migration", "quota_wait", "offline"}
WAIT_MODES = MODES - {"normal"}


def parse_time(value):
    if not isinstance(value, str):
        raise ValueError("TIMESTAMP_REQUIRED")
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("TIMESTAMP_OFFSET_REQUIRED")
    return t.astimezone(UTC)


def fmt(t):
    return t.isoformat()


def seconds(now, then):
    return max(0, int((now - then).total_seconds()))


def safe_time(value, now):
    try:
        t = parse_time(value)
        return t if t <= now else None
    except (ValueError, TypeError, OverflowError):
        return None


def lock_start(history, worker, now):
    # Direct workers receive no reservation until worker_prepared succeeds.
    starts = [safe_time(row.get("at"), now) for row in history
              if row.get("job") == worker and not row.get("planning")
              and row.get("event") in ("claim", "resume", "worker_prepared")]
    return min((value for value in starts if value is not None), default=None)


def thresholds(x):
    result = DEFAULT_THRESHOLDS.copy()
    if not isinstance(x, dict) or set(x) - set(result):
        raise ValueError("INVALID_MONITOR_THRESHOLDS")
    for k, v in x.items():
        if type(v) is not int or not 1 <= v <= 31_536_000:
            raise ValueError("INVALID_MONITOR_THRESHOLD " + k)
        result[k] = v
    return result


class Snapshot:
    """Only implements the read side of Queue's store interface."""
    def __init__(self, project, snapshot):
        self.project = project
        self.model = ModelBasis(project)
        self.ref = snapshot["ref"]
        self.board = snapshot["board"]
        self.issues = snapshot["issues"]
        from .ledger import acknowledged, witness
        if self.board.get("version")==4:
            witness(self,self.ref,self.board)
        acknowledged(self,self.ref,self.board)
        if self.ref is not None and not re.fullmatch("[0-9a-f]{40}", self.ref):
            raise ValueError("SNAPSHOT_REF")
        if self.ref is None and self.board.get("seq") != 0:
            raise ValueError("SNAPSHOT_REF_REQUIRED")
        if not isinstance(self.issues, dict):
            raise ValueError("SNAPSHOT_ISSUES")
        for k, v in self.issues.items():
            if (str(v["number"]) != k or not k.isdecimal() or k == "0"
                    or len(v["notes"]) != v["comments"]
                    or len({c["id"] for c in v["notes"]}) != len(v["notes"])):
                raise ValueError("SNAPSHOT_CHANGED " + str(k))

    def snapshot(self):
        return self.ref, self.board, self.issues


def previous_state(project, previous, now):
    if previous is None:
        return {"alerts": {}, "eligible_since": {}, "observed_since": {}}
    if (not isinstance(previous, dict) or previous.get("version") != VERSION
            or previous.get("project") != project.identity
            or previous.get("repository") != project.repository
            or safe_time(previous.get("at"), now) is None):
        # Never carry notifications across projects or clock reversal.
        return {"alerts": {}, "eligible_since": {}, "observed_since": {}}
    for k in ("alerts", "eligible_since", "observed_since"):
        if not isinstance(previous.get(k), dict):
            return {"alerts": {}, "eligible_since": {}, "observed_since": {}}
    return previous


def runtime_view(project, runtime, now, limits):
    """Validate the trusted adapter envelope; never infer running from a grant."""
    state = {"quality": "unknown", "coverage": "unknown", "actual_running": None,
             "observed_running": None, "mode": "unknown", "records": {}, "reason": None}
    if runtime is None:
        state["reason"] = "execution_adapter_not_connected"
        return state
    try:
        at = parse_time(runtime["observed_at"])
        if at > now:
            raise ValueError("runtime_clock_in_future")
        if runtime.get("project") != project.identity:
            raise ValueError("runtime_project_mismatch")
        if seconds(now, at) > limits["runtime_fresh_s"]:
            state["reason"] = "execution_observation_stale"
            return state
        if runtime["coverage"] not in ("complete", "partial"):
            raise ValueError("execution_coverage_invalid")
        mode = runtime.get("mode", "normal")
        if mode not in MODES:
            raise ValueError("execution_mode_invalid")
        rows = {}
        if not isinstance(runtime["actors"], list):
            raise ValueError("execution_actors_not_list")
        for raw in runtime["actors"]:
            key = raw["job"]
            if (not isinstance(key, str) or not key or key in rows
                    or raw["role"] not in project.roles or raw["state"] not in OBSERVED_STATES):
                raise ValueError("execution_actor_identity_invalid")
            thread = raw.get("thread")
            if thread is not None and (not isinstance(thread, str) or not thread):
                raise ValueError("execution_thread_invalid")
            if raw["state"] in {"running"} | TERMINAL and not thread:
                raise ValueError("execution_thread_required")
            actor = {k: raw[k] for k in ("job", "role", "state")}
            actor["thread"] = thread
            for field in ("started_at", "heartbeat_at", "ended_at"):
                if raw.get(field) is not None:
                    value = parse_time(raw[field])
                    if value > at:
                        raise ValueError("execution_timestamp_in_future")
                    actor[field] = fmt(value)
            rows[key] = actor
        coverage = runtime["coverage"]
        known = all(r["state"] != "unknown" for r in rows.values())
        counts = {r: sum(a["role"] == r and a["state"] == "running" for a in rows.values())
                  for r in project.roles}
        complete = coverage == "complete" and known
        state.update(quality="confirmed" if complete else "partial", coverage=coverage,
                     mode=mode, records=rows, observed_at=fmt(at),
                     observed_running=counts, actual_running=counts if complete else None,
                     reason=None if complete else "execution_observation_partial")
        if mode in WAIT_MODES:
            evidence = runtime.get("mode_reason")
            if not isinstance(evidence, str) or not evidence.strip():
                # A pause/limit is not inferred from missing actors.
                state.update(mode="unknown", reason="execution_mode_evidence_missing")
            else:
                state["mode_reason"] = evidence[:300]
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        state["reason"] = "execution_observation_invalid:" + str(exc)[:100]
    return state


def record_history(project, queue, now):
    """Authenticated, canonical Issue records only; same-seq repeats deduped.

    Head consistency is checked by Queue before this. Historical comments
    lack a separate hash-chain proof; conflicting historical records are
    marked unknown for trend analysis, not assumed to be valid.
    """
    rows = {}
    bad = []
    hidden = unpublished(queue)
    for n, issue in queue.issues.items():
        head = queue.managed.get(n)
        if not head:
            continue
        by_seq = {}
        malformed = False
        for c in issue["notes"]:
            if ((c.get("user") or {}).get("login") != project.owner
                    or not c["body"].startswith(project.record_marker)):
                continue
            try:
                if queue.board["version"] == 4 and c["body"].startswith(project.record_marker+"\nWorkflow display v4 "):
                    continue
                r = decode(c["body"], project)
                if (r.get("issue") != n or type(r.get("seq")) is not int
                        or r["seq"] > head["seq"] or r["seq"] < 1):
                    raise ValueError("noncanonical_history")
                if sha(c["body"].encode()) in hidden:continue
                if r["seq"] in by_seq and by_seq[r["seq"]] != r:
                    raise ValueError("conflicting_history")
                by_seq[r["seq"]] = r
            except (ValueError, TypeError, KeyError, IndexError):
                malformed = True
        if queue.board["version"] == 4:
            from .ledger import receipt
            for h, event in queue.board["ledger"]["events"].items():
                if h not in hidden and event["ticket"]["issue"] == n:
                    r = receipt(queue.board, h, project)
                    if by_seq.get(r["seq"], r) != r:
                        malformed = True
                    by_seq[r["seq"]] = r
        if malformed:
            bad.append(n)
            continue
        rows[n] = [v for _, v in sorted(by_seq.items())]
        if any(safe_time(v.get("at"), now) is None for v in rows[n]):
            bad.append(n)
            del rows[n]
    return rows, sorted(bad)


def finding(code, subject, severity, message, evidence, action, *, domain="queue"):
    # Stable identity independent of seconds or snapshot sequence.
    return {"id": code + ":" + str(subject), "code": code, "subject": str(subject),
            "severity": severity, "domain": domain, "message": message,
            "evidence": evidence, "recommended_action": action,
            "investigate": severity in ("warning", "error")}


def classify_error(exc):
    reason = str(exc).split(" ", 1)[0]
    return {
        "RESERVATION_OVERLAP": "RESERVATION_OVERLAP",
        "RESERVATION_CORRUPT": "RESERVATION_CORRUPT",
        "INCONSISTENT_JOB": "INCONSISTENT_JOB",
        "THREAD_BUSY": "DUPLICATE_ACTOR",
        "ROLE_CAPACITY": "CAPACITY_EXCEEDED",
        "TOTAL_CAPACITY": "CAPACITY_EXCEEDED",
        "MODEL_LANE_CONFLICT": "MODEL_LANE_CONFLICT",
        "CONFIG_MISMATCH": "CONFIG_MISMATCH",
        "MIGRATION_NOT_CONFIGURED": "CONFIG_MISMATCH",
        "RECORD_MISSING": "RECEIPT_INCONSISTENT",
        "ORPHAN_RECORD": "RECEIPT_INCONSISTENT",
    }.get(reason, "SNAPSHOT_INVALID")


def notify(findings, prev, now, limits, uncertain):
    old = prev.get("alerts", {})
    new = {}
    events = []
    for f in findings:
        if not f["investigate"]:
            continue
        k = f["id"]
        before = old.get(k) if isinstance(old.get(k), dict) else None
        last = safe_time(before.get("notified_at"), now) if before else None
        kind = ("raised" if not before or last is None else
                "changed" if before.get("severity") != f["severity"] else
                "reminder" if seconds(now, last) >= limits["reminder_s"] else None)
        if kind:
            events.append({"event": kind, "id": k, "finding": f})
        new[k] = {"id": k, "domain": f["domain"], "severity": f["severity"],
                  "code": f["code"], "subject": f["subject"],
                  "first_seen": before.get("first_seen", fmt(now)) if before else fmt(now),
                  "notified_at": fmt(now) if kind else fmt(last), "verified": True}
    for k, before in old.items():
        if k in new or not isinstance(before, dict):
            continue
        if before.get("domain") in uncertain:
            # A broken or disconnected observation is not evidence of recovery.
            new[k] = before | {"verified": False}
        else:
            events.append({"event": "cleared", "id": k,
                           "code": before.get("code"), "subject": before.get("subject"),
                           "evidence": "finding_absent_in_current_valid_observation"})
    return new, events


def execution_state(row, actor, coverage):
    """Display only. Preserve durable reservations and independent runtime counts."""
    if row["state"] != "running":
        return row["state"]
    if actor is None:
        return "launch_wait" if coverage == "complete" else "unknown"
    if actor["role"] != row["role"] or (actor.get("thread") and actor["thread"] != row["thread"]):
        return "unknown"
    if actor["state"] == "starting":
        return "launch_wait"
    if actor["state"] in TERMINAL:
        return "callback_wait"
    if actor["state"] == "running" and actor.get("thread") == row["thread"]:
        return "running"
    return "unknown"


def assess(project, payload, *, now=None, local_host=False):
    if now is None:
        now = datetime.now(UTC)
    if isinstance(now, str):
        now = parse_time(now)
    if now.tzinfo is None:
        raise ValueError("TIMESTAMP_OFFSET_REQUIRED")
    limits = thresholds(payload.get("thresholds", {}))
    prev = previous_state(project, payload.get("previous"), now)
    expect_runtime = payload.get("expect_runtime", False)
    if type(expect_runtime) is not bool:
        raise ValueError("EXPECT_RUNTIME_BOOLEAN")
    runtime = runtime_view(project, payload.get("runtime"), now, limits)
    findings, uncertain = [], set()
    observed_since, eligible_since = {}, {}
    stats = {"project": project.identity, "repository": project.repository,
             "configured": project.capacity.copy(), "configured_total": project.total_limit,
             "actual_running": runtime["actual_running"],
             "actual_running_total": (sum(runtime["actual_running"].values()) if runtime["actual_running"] is not None else None),
             "observed_running": runtime["observed_running"],
             "execution_quality": runtime["quality"], "execution_mode": runtime["mode"],
             "durable_assigned": None, "durable_running": None, "eligible": None,
             "snapshot_status": "unknown"}
    def add(*a, **kw):
        findings.append(finding(*a, **kw))

    def remember(key):
        old = safe_time(prev.get("observed_since", {}).get(key), now)
        value = old or now
        observed_since[key] = fmt(value)
        return seconds(now, value)

    def age(row, subject):
        t = safe_time(row.get("at"), now)
        if t is None:
            add("RECORD_TIME_UNKNOWN", subject, "warning", "Cannot establish transition time.",
                {"seq": row.get("seq")}, "Inspect trusted receipt and clocks.")
        return seconds(now, t) if t is not None else None

    try:
        snapshot = payload["snapshot"]
        if snapshot.get("error"):
            raise ValueError("SNAPSHOT_READ_FAILED " + str(snapshot["error"])[:180])
        captured = parse_time(snapshot["captured_at"])
        if captured > now:
            raise ValueError("SNAPSHOT_CLOCK")
        if seconds(now, captured) > limits["snapshot_fresh_s"]:
            raise ValueError("SNAPSHOT_STALE")
        queue = Queue(Snapshot(project, snapshot), local_host=local_host)
        stats.update(snapshot_status="verified", seq=queue.board["seq"], ref=queue.rev,
                     captured_at=fmt(captured), basis=effective_basis(queue))
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
        code = classify_error(exc)
        add(code, "board", "error", "Queue could not be safely verified.",
            {"error": str(exc)[:220]}, "Read a fresh complete board/receipt snapshot; do not dispatch or release.",
            domain="snapshot")
        uncertain.update({"queue", "runtime", "history"})
        # Runtime observations alone are insufficient to claim the workflow status.
        queue = None

    if runtime["quality"] != "confirmed":
        add("ACTUAL_INSTANCE_UNKNOWN", "execution", "warning" if expect_runtime else "info",
            "Actual worker count is not established by the available execution observations.",
            {"reason": runtime.get("reason"), "coverage": runtime["coverage"]},
            "Connect or refresh a trusted launcher/task-status adapter.", domain="runtime")
        if runtime["quality"] == "unknown":
            uncertain.add("runtime")
    if runtime["mode"] in WAIT_MODES:
        add("CONTROLLER_WAIT", "dispatch", "info", "Controller explicitly reports a planned or imposed wait.",
            {"mode": runtime["mode"], "reason": runtime.get("mode_reason")},
            "Wait for the documented condition to clear; do not force dispatch.")

    if queue is not None:
        active = queue.active_rows
        status = queue.status()
        if status.get("pending_promotion"):
            plan = status["pending_promotion"]
            stats["basis"] = status["basis"]
            add("PROMOTION_RECONCILE_REQUIRED", plan["issue"], "error",
                "Working-basis confirmation is missing.",
                {"issue":plan["issue"],"seq":plan["seq"],"revision":plan["revision"]},
                "Verify the pending promotion and reconcile the exact state before dispatch.")
        history, bad_history = record_history(project, queue, now)
        from .flow_metrics import report
        stats["flow"] = report(queue, history, bad_history, runtime, now)
        if bad_history:
            add("HISTORY_UNCERTAIN", "records", "warning", "Some historical receipt sequences cannot be confirmed.",
                {"issues": bad_history}, "Verify historical receipts before inferring recurring failure.", domain="history")
            uncertain.add("history")
        counts = lambda state: {r: sum(v["role"] == r and v["state"] == state for v in active.values())
                                for r in project.roles}
        eligible = collections.Counter(o["role"] for o in queue.eligible if status["status"] == "available")
        states = collections.Counter(r["state"] for r in queue.managed.values())
        blocked = collections.Counter(v.split(":", 1)[0] for v in queue.blocked.values())
        stats.update(queue_status=status["status"], durable_assigned=counts("assigned"),
                     durable_running=counts("running"), eligible={r: eligible[r] for r in project.roles},
                     next=status["next"], ready_unblocked=queue.ready_count,
                     ready_records=states["ready"], review_wait=states["review_wait"],
                     tracked_states=dict(states), blocked_counts=dict(blocked),
                     reserved_resource_count=len(queue.reserved))
        stats["effective_configured_total"] = status["effective_max"]
        stats["nominal_free_by_role"] = {r: max(0, project.capacity[r] - stats["durable_assigned"][r] - stats["durable_running"][r])
                                          for r in project.roles}
        stats["nominal_free_total"] = max(0, project.total_limit - len(active))
        if project.workflow:
            stats["outbox"]=status.get("outbox",{})
            stats["inspection_events"]=[{k:r.get(k) for k in ("event","basis","perspective","state","thread","job","reason")} for r in status["inspection_events"]]
            for r in queue.inspections.values():
                if any(f["state"]=="posting" for f in r["findings"]):
                    add("ISSUE_CREATION_PENDING",r["event"],"warning" if stats["outbox"].get("hard_block") else "info","Inspection finding Issue publication requires receipt reconciliation.",{"event":r["event"]},"Find the exact marker; never blindly repeat the POST.")
        stats["jobs"] = []
        stats["reservations"] = []
        reserved_rows = [r for r in queue.rows.values() if project.component and "release_proof" not in r and not r.get("planning")
                         and r.get("state") in ("assigned", "running", "review_wait")
                         and r.get("role") in ("worker", "review")]
        whole = [r for r in reserved_rows if project.whole(r.get("scope"))]
        stats["whole_exclusive"] = [r["issue"] for r in whole]
        # Queue checks effective overlap; this independently highlights whole-mode invariants.
        if whole and len(reserved_rows) != 1:
            add("WHOLE_EXCLUSIVITY_CONFLICT", "board", "error",
                "Whole-model reservation overlaps another model reservation.",
                {"whole_issues": stats["whole_exclusive"],
                 "reserved_issues": [r["issue"] for r in reserved_rows]},
                "Freeze new claims and reconcile exact board/receipt ownership.")
        if status["status"] == "needs_repair" and queue.missing:
            n = queue.missing["issue"]
            wait = age(queue.rows[n], n)
            sev = "warning" if wait is None or wait >= limits["pending_receipt_s"] else "info"
            add("PENDING_RECEIPT", n, sev,
                "Board references a receipt not present among authenticated Issue comments.",
                {"issue": n, "seq": queue.board["seq"], "seconds": wait},
                "Inspect sender and exact pending receipt; only operator-confirmed repair may post it.")
        if status["status"] == "migration_required":
            add("MIGRATION_REQUIRED", "board", "info", "Current board requires explicit migration.",
                {"seq": queue.board["seq"]}, "Use the documented drained migration and preflight.")
        # Determine actual scheduler eligibility, never equate raw ready tickets with dispatchable work.
        if status["status"] == "available" and runtime["mode"] not in WAIT_MODES:
            last_claim = {}
            for rows in history.values():
                for r in rows:
                    if r.get("event") in ("claim", "resume") and r.get("role") in project.roles:
                        t = safe_time(r.get("at"), now)
                        if t is not None:
                            last_claim[r["role"]] = max(t, last_claim.get(r["role"], t))
            for role in eligible:
                old = safe_time(prev.get("eligible_since", {}).get(role), now)
                since = old or now
                if role in last_claim:
                    since = max(since, last_claim[role])
                eligible_since[role] = fmt(since)
                wait = seconds(now, since)
                if wait >= limits["dispatch_stall_s"]:
                    add("ELIGIBLE_NOT_DISPATCHED", role, "warning",
                        "Dispatcher has eligible work with available capacity but no recent observed claim.",
                        {"role": role, "seconds_observed": wait,
                         "eligible_issues": [o["issue"] for o in queue.eligible if o["role"] == role],
                         "next": status["next"], "controller_mode": runtime["mode"]},
                        "Check scheduler invocation, actor launcher and any unreported limit; use normal tick only after reconciliation.")
        elif queue.ready_count or stats["ready_records"] or stats["review_wait"]:
            add("WORK_WAITING", "queue", "info",
                "Work is present but the current scheduler is waiting.",
                {"queue_status": status["status"], "blocked_counts": dict(blocked),
                 "whole_exclusive": stats["whole_exclusive"], "eligible": stats["eligible"]},
                "Inspect prerequisites, current reservations and controller mode; do not bypass scheduler.")
        if runtime["quality"] != "unknown":
            actors = runtime["records"]
            by_thread = collections.defaultdict(list)
            for job, a in actors.items():
                if a["state"] == "running" and a["thread"]:
                    by_thread[a["thread"]].append(job)
            for thread, jobs in by_thread.items():
                if len(jobs) > 1:
                    add("DUPLICATE_RUNNING_ACTOR", thread, "error",
                        "Execution adapter reports one actor running multiple jobs.",
                        {"thread": thread, "jobs": sorted(jobs)},
                        "Check adapter binding and exact task ownership.", domain="runtime")
            for job, a in actors.items():
                if job not in active and a["state"] in ("starting", "running"):
                    t = safe_time(a.get("started_at"), now)
                    wait = seconds(now, t) if t is not None else remember("orphan:" + job)
                    if wait >= limits["actor_missing_s"]:
                        add("ORPHAN_INSTANCE", job, "error",
                            "Execution adapter observes an instance with no matching durable active job.",
                            {"job": job, "thread": a["thread"], "role": a["role"], "seconds": wait},
                            "Inspect task and receipt provenance before operator decides how to stop or reconcile.", domain="runtime")
            known_counts = runtime["actual_running"]
            if known_counts is not None and (any(known_counts[r] > project.capacity[r] for r in project.roles)
                    or sum(known_counts.values()) > project.total_limit):
                add("ACTUAL_CAPACITY_EXCEEDED", "execution", "error",
                    "Observed running instances exceed configured limits.",
                    {"actual": known_counts, "capacity": project.capacity},
                    "Freeze new launches; reconcile launcher inventory and exact job records.", domain="runtime")
            if (whole or not project.component) and known_counts is not None and known_counts["worker"] + known_counts["review"] > 1:
                add("ACTUAL_WHOLE_CONFLICT", "execution", "error",
                    "Observed model-lane instances overlap a whole-model reservation.",
                    {"actual": known_counts, "whole_issues": stats["whole_exclusive"]},
                    "Freeze new launches and investigate without changing existing grants.", domain="runtime")
        else:
            actors = {}
        stats["launch_wait_total"] = 0
        for job, r in active.items():
            wait = age(r, job)
            starts = [safe_time(v.get("at"), now) for v in history.get(r["issue"], [])
                      if v.get("job") == job and v.get("event") == "start"]
            starts = [t for t in starts if t is not None]
            stage_age = seconds(now, min(starts)) if starts and r["state"] == "running" else wait
            a = actors.get(job)
            phase = execution_state(r, a, runtime["coverage"])
            if phase == "launch_wait":
                stats["launch_wait_total"] += 1
            stats["jobs"].append({"execution_state": phase, "job": job, "issue": r["issue"], "role": r["role"], "state": r["state"],
                                  "thread": r.get("thread"), "scope": r.get("scope", []),
                                  "quality_pending": bool(r.get("quality_pending")),
                                  "seconds_since_transition": wait, "stage_seconds": stage_age,
                                  "observed_actor_state": a["state"] if a is not None else "unknown",
                                  "input_changed": queue.info[r["issue"]]["source"] != r["source"] if r["role"]!="inspection" else False,
                                  "base_stale": r.get("basis") != status["basis"]})
            if wait is None:
                continue
            ev = {"job": job, "issue": r["issue"], "role": r["role"],
                  "thread": r.get("thread"), "seconds_since_transition": wait}
            if r["state"]=="assigned" and r.get("quality_pending"):
                if wait>=limits["quality_capture_s"] and runtime["mode"] not in WAIT_MODES:
                    add("QUALITY_CAPTURE_LONG",job,"warning",
                        "Pre-review quality capture has exceeded its expected duration; no reviewer has been launched.",
                        ev,"Inspect trusted capture process/spool and exact receipt; do not bypass the quality gate.")
                continue
            if r["state"] == "assigned" and wait >= limits["assigned_s"]:
                if runtime["mode"] not in WAIT_MODES:
                    add("ASSIGNMENT_NOT_STARTED", job, "warning",
                        "Confirmed assignment has not reached durable start.", ev,
                        "Inspect launcher/start receipt; do not start a duplicate actor.")
            if r["state"] == "running" and stage_age >= limits[r["role"] + "_s"]:
                add("RUNNING_STAGE_LONG", job, "warning",
                    "A durable stage has exceeded its configured duration.",
                    ev | {"event": r.get("event"), "stage_seconds": stage_age, "duration_lower_bound": not bool(starts)},
                    "Check task heartbeat, last progress and workload; prolonged work alone is not failure.")
            if r["state"] != "running" or runtime["quality"] == "unknown":
                continue
            a = actors.get(job)
            if a is None:
                # Partial adapter coverage never proves a missing actor.
                if runtime["coverage"] == "complete":
                    elapsed = remember("missing:" + job)
                    if wait >= limits["actor_missing_s"] and elapsed >= limits["actor_missing_s"]:
                        add("RUNNING_INSTANCE_MISSING", job, "error",
                            "Durable start has no execution instance in successive complete observations.",
                            ev | {"seconds_observed_missing": elapsed},
                            "Reconcile active task identity and callback receipt; never release automatically.", domain="runtime")
                continue
            if a["thread"] != r["thread"] or a["role"] != r["role"]:
                if a["state"] != "unknown":
                    add("INSTANCE_IDENTITY_MISMATCH", job, "error",
                        "Observed actor/thread does not match the durable job.",
                        ev | {"observed_thread": a["thread"], "observed_role": a["role"]},
                        "Reconcile launcher binding before dispatch or callback.", domain="runtime")
                continue
            if a["state"] in TERMINAL:
                t = safe_time(a.get("ended_at"), now)
                waiting = seconds(now, t) if t else remember("terminal:" + job)
                if waiting >= limits["callback_s"]:
                    add("TERMINAL_CALLBACK_MISSING", job, "error",
                        "Execution ended but the durable record remains running.",
                        ev | {"execution_state": a["state"], "seconds_since_end": waiting},
                        "Inspect task output and exact authenticated callback; do not replay uncertain finish.", domain="runtime")
            elif a["state"] == "starting" and wait >= limits["actor_missing_s"]:
                add("INSTANCE_START_STALLED", job, "warning",
                    "Durable start exists but execution is still starting.", ev,
                    "Inspect launch handoff and task status.", domain="runtime")
            elif a["state"] == "running" and a.get("heartbeat_at"):
                heartbeat = parse_time(a["heartbeat_at"])
                stale = seconds(now, heartbeat)
                if stale >= limits["heartbeat_s"]:
                    add("ACTOR_HEARTBEAT_STALE", job, "warning",
                        "Observed running actor has not reported a recent heartbeat.",
                        ev | {"heartbeat_age_s": stale}, "Inspect actual task progress and status.", domain="runtime")
        # A reservation persists into review_wait/review integration even when
        # the original worker is no longer an active process.
        for r in reserved_rows:
            n = r["issue"]
            wait = age(r, "reservation-" + n)
            if wait is None:
                continue
            worker = r.get("worker_job", r.get("job"))
            start = lock_start(history.get(n, []), worker, now)
            lock_age = seconds(now, start) if start is not None else wait
            stats["reservations"].append({"issue": n, "state": r["state"], "job": r.get("job"),
                                          "scope": r.get("scope"), "seconds": lock_age,
                                          "duration_lower_bound": start is None})
            if lock_age >= limits["reservation_s"]:
                add("RESERVATION_LONG", n, "warning", "A model reservation has persisted for a long time.",
                    {"issue": n, "job": r.get("job"), "state": r["state"],
                     "scope": r.get("scope"), "seconds": lock_age,
                     "duration_lower_bound": start is None},
                    "Inspect worker and review progress plus dependency constraints; reservation remains protected.")
        for r in queue.managed.values():
            if r.get("state") != "review_wait":
                continue
            n = r["issue"]
            wait = age(r, "review-wait-" + n)
            if wait is not None and wait >= limits["review_wait_s"]:
                add("REVIEW_WAIT_LONG", n, "warning", "Submitted candidate has waited for independent review.",
                    {"issue": n, "seconds": wait, "review_slot_used": stats["durable_assigned"]["review"] + stats["durable_running"]["review"],
                     "blocked": queue.blocked.get(n)},
                    "Inspect review capacity and candidate handoff; do not approve automatically.")
        for n, rows in history.items():
            # Count terminal failures/holds/revisions since last successful review.
            attempts = []
            for r in rows:
                if r.get("state") == "reviewed":
                    attempts = []
                elif r.get("state") in ("held", "failed") and r.get("event") in ("finish", "fail", "release", "conflict"):
                    t = safe_time(r.get("at"), now)
                    if t and seconds(now, t) <= limits["repeat_window_s"]:
                        attempts.append(r)
            if len(attempts) >= limits["repeat_terminal_count"]:
                codes = collections.Counter((v.get("verdict") or v.get("event")) for v in attempts)
                add("REPEATED_HOLD_REVISE", n, "warning",
                    "Multiple unsuccessful terminal decisions occurred on the same issue.",
                    {"issue": n, "count": len(attempts), "kinds": dict(codes),
                     "last_sequences": [v["seq"] for v in attempts[-8:]]},
                    "Review repeated causes and scope/material support; avoid endless automatic retries.", domain="history")
        # If coverage became partial, an absent runtime finding may be unverified.
        if runtime["quality"] != "confirmed":
            uncertain.add("runtime")

    # Invalid/stale snapshots preserve unresolved alert state, but reset stall timers.
    new_alerts, events = notify(findings, prev, now, limits, uncertain)
    result_state = {"version": VERSION, "repository": project.repository, "project": project.identity,
                    "at": fmt(now), "alerts": new_alerts, "eligible_since": eligible_since,
                    "observed_since": observed_since}
    return {"version": VERSION, "at": fmt(now), "read_only": True,
            "metrics": stats, "findings": sorted(findings, key=lambda f: (f["severity"] == "info", f["id"])),
            "notifications": events,
            "diagnose": [e["finding"] for e in events if "finding" in e],
            "unverified_alert_ids": sorted(k for k, v in new_alerts.items() if not v.get("verified")),
            "state": result_state}


def capabilities():
    return {"version": VERSION, "monitor": "available", "entrypoint": "python -m studio.monitor",
            "read_only": True, "requires": ["trusted project config", "complete board and Issue receipt snapshot"],
            "actual_instance_counts": {"status": "requires_adapter",
                "requires": ["fresh, project-scoped execution inventory", "explicit complete coverage"],
                "absent_or_partial": "unknown"},
            "diagnosis": {"status": "available", "entrypoint": "output.diagnose",
                          "launches_llm": False, "mutates_board": False},
            "notification_state": {"status": "available", "requires": ["return prior output.state on next poll"]},
            "thresholds": DEFAULT_THRESHOLDS.copy()}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", help="trusted project configuration (required except capabilities)")
    p.add_argument("--capabilities", action="store_true")
    p.add_argument("--github-read", action="store_true", help="fetch configured board/Issues using read-only GET")
    p.add_argument("--now", help="explicit observation time, ISO with timezone; for testing/replay")
    a = p.parse_args()
    if a.capabilities:
        print(data(capabilities()).decode())
        return
    if not a.config:
        p.error("--config required")
    project = load(a.config)
    payload = json.load(sys.stdin, object_pairs_hook=unique)
    if not isinstance(payload, dict):
        raise ValueError("OBJECT_REQUIRED")
    if a.github_read:
        if "snapshot" in payload:
            raise ValueError("SNAPSHOT_AND_GITHUB_READ")
        try:
            store = GitHub(False, project)
            repo = store.api("")
            if repo["full_name"] != project.repository or repo["private"] is not True:
                raise ValueError("PRIVATE_REPO_REQUIRED")
            ref, board, issues = store.snapshot()
            observed=Queue(Snapshot(project,dict(ref=ref,board=board,issues=issues)))
            store.model.verify_source(store.api, effective_basis(observed), metadata_only=True)
            if store.board()[0] != ref:
                raise ValueError("SNAPSHOT_CHANGED")
            payload["snapshot"] = {"ref": ref, "board": board, "issues": issues,
                                   "captured_at": fmt(datetime.now(UTC))}
        except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
            payload["snapshot"] = {"error": str(e)[:180]}
    result = assess(project, payload, now=a.now)
    print(data(result).decode())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, KeyError, OSError, AttributeError) as e:
        print(data({"error": str(e)[:300], "read_only": True, "diagnose": []}).decode())
        sys.exit(2)
