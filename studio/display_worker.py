"""Consume immutable v4 display entries independently. No queue mutations."""
import argparse
import os
import subprocess
import sys
from pathlib import Path

from .api import data, need
from .dispatch import Queue
from .durable import verify_migration_history
from .issue_store import GitHub
from .ledger import display, receipt
from .project import load
from .promotion import effective_basis, unpublished, publishable


def run(store, publish=False, limit=1):
    need(type(limit) is int and 1 <= limit <= 100, "DISPLAY_LIMIT")
    q = Queue(store)
    need(q.board["version"] == 4 and q.rev, "DISPLAY_LEDGER_REQUIRED")
    verify_migration_history(store, (q.rev, q.board, q.issues), drained=False)
    root = Path(q.model.root) / "ledger-display-v4" / q.project.identity
    if publish:
        store.authorize()
        need(root.resolve() == root, "DISPLAY_PATH")
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        need(root.is_dir() and root.stat().st_uid == os.getuid()
             and root.stat().st_mode & 0o077 == 0, "DISPLAY_PATH")
    result = dict(launch=False, run=False, written=[], delivered=0, pending=0, uncertain=[])
    events = q.board["ledger"]["events"]
    hidden = unpublished(q)
    for n,row in q.rows.items():
        if row["state"]=="reviewed" and row.get("candidate")==effective_basis(q) and not publishable(q,row):
            hidden.add(q.board["heads"][n])
    attempted = 0
    for key in sorted(q.board["display_outbox"], key=lambda h: events[h]["attempt"]["seq"]):
        if key in hidden:
            continue
        n = receipt(q.board, key, q.project)["issue"]
        body = display(q.project, key, events[key])
        hits = [c for c in q.issues[n]["notes"] if c["user"]["login"] == q.project.owner
                and c["body"] == body]
        path = root / key
        if len(hits) == 1:
            result["delivered"] += 1
            continue
        if hits or path.exists():
            result["uncertain"].append(key)
            continue
        if not publish or attempted >= limit:
            result["pending"] += 1
            continue
        # Exclusive local intent lives independently of Git CAS and is never
        # cleared on timeout. Only an exact observed owner comment resolves it.
        try:
            fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            result["uncertain"].append(key)
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(data([q.rev, n, key]))
            f.flush()
            os.fsync(f.fileno())
        fd = os.open(root, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        attempted += 1
        try:
            store.post(n, body)
            result["written"].append(key)
        except (ValueError, OSError, TypeError, KeyError, subprocess.TimeoutExpired):
            result["uncertain"].append(key)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", required=True)
    p.add_argument("--live", action="store_true")
    p.add_argument("--limit", type=int, default=1)
    a = p.parse_args()
    print(data(run(GitHub(a.live, load(a.config)), a.live, a.limit)).decode())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        print(data(dict(error=str(exc), launch=False, run=False)).decode())
        sys.exit(2)
