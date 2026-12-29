"""Durable local rehearsal for separate process callbacks."""

import argparse
from copy import deepcopy
import fcntl
import json
import os
import secrets
import sys
from pathlib import Path
from tempfile import gettempdir

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio.api import data, need, unique
from studio.basis import SEED
from studio.dispatch import ACTIONS, Queue
from studio.issue_store import OWNER, initial
from studio.project import Project, load
from studio.basis import ModelBasis


class Rehearsal:
    """Issue copies only. This store has no GitHub write transport."""

    def __init__(self, path, project=None):
        self.project = project or Project(load().cfg | {"total_limit": 1})
        self.model = ModelBasis(self.project)
        self.path = path
        self.state = json.loads(path.read_bytes())
        # Existing v1 drill sessions held the original seed. Only the simulator migrates.
        self.state["board"].setdefault("basis", SEED.copy())
        if self.state["board"]["version"] == 1:
            self.state["board"]["version"] = 2

    def snapshot(self):
        return self.state["board"]["seq"], self.state["board"], self.state["issues"]

    def authorize(self):
        pass

    def verify_input(self, n, source, base, *, metadata_only=False):
        need(self.state["issues"][n] == source, "SNAPSHOT_CHANGED")

    def verify_candidate(self, candidate, base):
        raise ValueError("DRILL_NO_PRIVATE_MODELS")

    def save(self):
        temp = self.path.with_suffix(".new")
        temp.write_bytes(data(self.state))
        temp.replace(self.path)

    def post(self, n, body):
        i = self.state["issues"][n]
        i["comments"] += 1
        i["notes"].append(
            {"id": 10**12 + i["comments"], "user": {"login": self.project.owner}, "body": body}
        )
        self.save()

    def state_history(self, revision):
        # Simulated immutable first-parent chain; the production GitHub
        # transport still uses its authenticated remote object reads.
        h=self.state.get("history",{})
        for seq in range(revision,-1,-1):
            need(str(seq) in h,"REHEARSAL_HISTORY_MISSING")
            yield seq,deepcopy(h[str(seq)]),seq-1 if seq else None

    def commit(self, previous, board):
        need(self.state["board"]["seq"] == previous, "STALE")
        h=self.state.setdefault("history",{})
        h.setdefault(str(previous),deepcopy(self.state["board"]))
        need(str(board["seq"]) not in h,"REHEARSAL_HISTORY_REUSE")
        h[str(board["seq"])]=deepcopy(board)
        self.state["board"] = board
        self.save()


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["init", "inject", *ACTIONS])
    p.add_argument("session", nargs="?")
    a = p.parse_args()
    session = a.session or secrets.token_hex(16)
    need(
        len(session) == 32 and all(k in "0123456789abcdef" for k in session), "SESSION"
    )
    folder = Path(gettempdir()) / ("sample-workflow-" + session)
    path = folder / "state.json"
    if a.action == "init":
        need(not a.session, "NEW_SESSION")
        folder.mkdir(mode=0o700)
        path.write_bytes(data({"board": initial(), "issues": {}}))
        return {"session": session, "status": "idle", "launch": False, "run": False}
    need(
        a.session and folder.owner() == Path.home().owner() and not folder.is_symlink(),
        "SESSION",
    )
    x = (
        {}
        if a.action in ("queue", "tick", "inject")
        else json.load(sys.stdin, object_pairs_hook=unique)
    )
    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        store = Rehearsal(path)
        if a.action == "inject":
            need(not store.state["issues"], "ALREADY_INJECTED")
            # Always generate fictional local issues; never access a real repo.
            from dispatch_drill import fixture
            for n in (303,202,101):
                store.state["issues"][str(n)]=fixture(n)
            store.save()
            return Queue(store).handle("queue", {})
        return Queue(store).handle(a.action, x)


if __name__ == "__main__":
    try:
        out = main()
        if isinstance(out.get("job"), dict):
            out["job"].update(allow_edit=False, simulation=True)
        print(data(out | {"simulation": True, "allow_edit": False}).decode())
    except (ValueError, TypeError, KeyError, OSError) as exc:
        print(
            data(
                {"error": str(exc), "simulation": True, "launch": False, "run": False}
            ).decode()
        )
        sys.exit(2)

