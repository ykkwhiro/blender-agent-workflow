"""Read-only observation adapter helpers. Coverage is never implied."""

from datetime import UTC, datetime


def local_host_inventory(host, project, *, coverage="partial", mode="normal", mode_reason=None):
    """Use only for the trusted Component Host instance being observed.

    'complete' requires caller's separate assurance that this is the sole
    execution host for the project. Process polling is not a heartbeat.
    """
    if coverage not in {"complete", "partial"}:
        raise ValueError("invalid coverage")
    actors = []
    for job, record in list(host.jobs.items()):
        status = record["process"].poll()
        # Optional actual observation stamps. A poll cannot reconstruct them.
        times = {k:record[k] for k in ("started_at","ended_at") if record.get(k)}
        state = "running" if status is None else "succeeded" if status == 0 else "failed"
        if status is None and "ended_at" in times:
            state = "unknown"  # completion and process lifetime disagree
        actors.append({**times, "job": job, "thread": record["thread"], "role": record["job"]["role"],
                       "state": state})
    result = {"project": project.identity, "observed_at": datetime.now(UTC).isoformat(),
              "coverage": coverage, "mode": mode, "actors": actors}
    if mode_reason:
        result["mode_reason"] = mode_reason
    return result
