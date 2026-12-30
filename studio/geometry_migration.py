"""Single CAS opt-in to guarded position edits on a quiescent component board."""
import argparse
import subprocess
import sys
from copy import deepcopy

from . import same_ref
from .api import data, need, sha
from .capacity_migration import checked, prepare
from .issue_store import GitHub
from .project import load


from .durable import migration_config,verify_migration_history

def validate_pair(old, new):
    need(old.component and new.component and "geometry_v1" not in old.model, "SOURCE")
    expected = deepcopy(old.cfg)
    policy = new.model["geometry_v1"]
    expected["model"]["geometry_v1"] = policy
    for scope in policy["regions"]:
        key = scope + ":xyz"
        need(scope not in old.scopes and key not in old.model["resources"], "NOT_ADDITIVE")
        expected["scopes"][scope] = [key]
        expected["model"]["resources"][key] = new.model["resources"][key]
    migration_config(old,new,expected)
    need(data(expected) == data(new.cfg) and old.identity != new.identity, "NON_GEOMETRY_CHANGE")


def migrate(old, new, reader, writer=None, *, expected=None):
    snapshot = reader.snapshot()
    verify_migration_history(reader,snapshot,audit_legacy=old.workflow)
    after, plan = prepare(old, new, *snapshot, validator=validate_pair, kind="geometry-v1")
    basis = after["basis"]
    need(basis == new.model["geometry_v1"]["origin"], "ORIGIN_MISMATCH")
    need(plan["next"] is None and all(x["state"] in ("reviewed", "held", "duplicate")
         for x in checked(old, *snapshot).rows.values()), "DRAIN_REQUIRED")
    if writer is not None:
        need(expected == plan["plan_sha256"], "STALE_PLAN")
    reader.model.verify_source(reader.api, basis)
    reader.delta().preflight(basis)
    probe = GitHub(False, new)
    summary = probe.delta().preflight(basis)
    if writer is None:
        return dict(plan, published=False, preflight=summary)
    writer.authorize()
    need(reader.snapshot() == snapshot, "SOURCE_CHANGED")
    writer.model.verify_source(writer.api, basis)
    # No ref force. A racing writer has the same parent, so only one can succeed.
    same_ref.preflight(new,after)
    try:
        tip=writer.commit(snapshot[0], after)
        rev, b, issues = writer.snapshot()
        need(rev != snapshot[0] and b == after, "READBACK_MISMATCH")
        current = checked(new, rev, b, issues)
        need(sha(data(current.rows)) == plan["records_sha256"], "RECORD_MISMATCH")
        same_ref.seal(old,new,writer,snapshot,tip,(rev,b,issues),plan,expected)
        return dict(plan, published=True, receipt_verified=True, published_ref=rev, preflight=summary)
    except Exception as exc:
        raise RuntimeError("UNCERTAIN_PUBLICATION_CHECK_REF_BEFORE_RETRY") from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--expected-plan")
    args = parser.parse_args()
    old, new = load(args.source), load(args.target)
    return migrate(old, new, GitHub(False, old), GitHub(True, new) if args.publish else None,
                   expected=args.expected_plan)


if __name__ == "__main__":
    try:
        print(data(main()).decode())
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, RuntimeError,
            OSError, subprocess.SubprocessError) as exc:
        print(data(dict(error=str(exc), published=None if isinstance(exc, RuntimeError) else False,
                        launch=False, run=False)).decode())
        sys.exit(2)
