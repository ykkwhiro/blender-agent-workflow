"""Pure transition planner for an authenticated connector research runner.

No network, no writes and no execution of Issue-supplied data. A trusted caller
supplies a freshly read board and complete Issue snapshot. It must perform the
documented checks, publish the exact CAS mutation, then post the exact receipt.
The result is provisional until both operations are verified by the caller.
"""
import argparse
import json
import sys
from copy import deepcopy

from .api import data, need, sha, unique
from .basis import ModelBasis
from .dispatch import Queue
from .project import DEFAULT_PATH, load

ACTIONS = ("queue", "tick", "start", "finish", "resume", "release", "fail", "repair", "check")


class ConnectorSnapshot:
    def __init__(self, project, payload):
        self.project = project
        self.model = ModelBasis(project)
        self.payload = deepcopy(payload)
        self.rev = payload["expected_sha"]
        self.board = payload["board"]
        self.issues = payload["issues"]
        need(self.rev is None or isinstance(self.rev, str) and len(self.rev) == 40
             and all(c in "0123456789abcdef" for c in self.rev), "EXPECTED_SHA")
        need(all(str(v["number"]) == n and len({c["id"] for c in v["notes"]}) ==
                 len(v["notes"]) == v["comments"] for n, v in self.issues.items()),
             "SNAPSHOT_CHANGED")
        need(self.board["version"] == 3, "MIGRATION_REQUIRED")
        self.mutation = None
        self.required_check = None

    def snapshot(self):
        return self.rev, self.board, self.issues

    def authorize(self):
        # Attestation is made by the trusted connector caller, not Issue content.
        auth = self.payload["authorization"]
        need(auth == {"repository": self.project.repository, "owner": self.project.owner,
                      "private": True, "push": True}, "PRIVATE_OWNER_REQUIRED")

    def verify_input(self, n, source, base, *, metadata_only=False):
        need(metadata_only, "RESEARCH_ONLY")
        branch = self.payload["basis_branch"]
        self.model.verify_source(lambda _: branch, base, metadata_only=True)
        need(source == self.issues[n], "SNAPSHOT_CHANGED")
        self.required_check = {"basis": base, "issue": n, "issue_digest": sha(data(source))}

    def verify_candidate(self, candidate, base):
        raise ValueError("RESEARCH_ONLY")

    def commit(self, previous, board):
        need(previous == self.rev and self.mutation is None, "STALE")
        self.mutation = {
            "repository": self.project.repository,
            "ref": self.project.state_ref,
            "expected_sha": self.rev,
            "force": False,
            "board": deepcopy(board),
            "comment": None,
            "required_check": self.required_check,
            "issues_digest": sha(data(self.issues)),
        }

    def post(self, n, body):
        need(self.mutation is not None and self.mutation["comment"] is None, "MUTATION_REQUIRED")
        self.mutation["comment"] = {"issue": n, "body": body, "expected_owner": self.project.owner}


def plan(project, payload):
    action = payload["action"]
    need(action in ACTIONS, "RESEARCH_ONLY")
    need("vertex_request" not in payload.get("input", {}), "DYNAMIC_REQUIRES_TRUSTED_LOCAL_MODEL")
    store = ConnectorSnapshot(project, payload)
    result = Queue(store, research_only=True).handle(action, payload.get("input", {}))
    return {"provisional": True, "result": result, "mutation": store.mutation}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", default=str(DEFAULT_PATH))
    a = p.parse_args()
    payload = json.load(sys.stdin, object_pairs_hook=unique)
    print(data(plan(load(a.config), payload)).decode())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, AttributeError, OSError, IndexError) as exc:
        print(data({"error": str(exc), "provisional": True, "mutation": None,
                    "launch": False, "run": False}).decode())
        sys.exit(2)
