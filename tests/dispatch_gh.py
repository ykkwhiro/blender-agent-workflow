"""Test-only REST double. No imports of the production client, no outbound calls."""

import base64
import fcntl
import json
import sys
import uuid
from pathlib import Path

root = Path(__file__).parent
repo = "fixture-owner/private-work-example"
owner = {"login": "fixture-owner"}
ref = "refs/heads/state/sample-workflow"
assert sys.argv[1:4] == ["api", "--hostname", "github.com"]
method, endpoint = sys.argv[5:7]
payload = json.load(sys.stdin) if method != "GET" else None
lock = (root / "lock").open("a")
fcntl.flock(lock, fcntl.LOCK_EX)
issues = json.loads((root / "issues").read_text())
board = root / "board"
current = board.read_text() if board.exists() else None


def reply(data):
    print(json.dumps(data))
    sys.exit(0)


if endpoint == "user":
    reply(owner)
assert endpoint.startswith("repos/" + repo)
path = endpoint[len("repos/" + repo) :].lstrip("/")
if method == "GET":
    if path == "branches/candidate%2Finitial":
        reply(
            {
                "name": "candidate/initial",
                "commit": {"sha": "0000000000000000000000000000000000000000"},
            }
        )
    if path.startswith("branches/work%2Fsample-"):
        reply(
            {
                "name": path.split("/", 1)[1].replace("%2F", "/"),
                "commit": {"sha": "c" * 40},
            }
        )
    if path.startswith("compare/"):
        assert path.endswith("..." + "c" * 40 + "?per_page=1")
        reply(
            {
                "status": "ahead",
                "merge_base_commit": {"sha": path.split("/")[1].split(".")[0]},
            }
        )
    if path.startswith("issues/") and path.split("/")[-1].isdigit():
        reply(issues[path.split("/")[-1]])
    if path == "":
        reply({"full_name": repo, "private": True, "permissions": {"push": True}})
    if path == "git/matching-refs/heads/state/sample-workflow":
        reply([{"ref": ref, "object": {"sha": current}}] if current else [])
    if path.startswith("contents/queue.json?ref="):
        c = json.loads((root / path.split("=")[1]).read_text())
        reply({"content": base64.b64encode((root / c["tree"]).read_bytes()).decode()})
    if path.startswith("issues?state=all&"):
        reply(
            [
                {k: v for k, v in item.items() if k != "notes"}
                for item in issues.values()
            ]
        )
    if path.startswith("issues/comments?"):
        reply([c for item in issues.values() for c in item["notes"]])
if method == "POST" and path in ("git/trees", "git/commits"):
    key = uuid.uuid4().hex
    (root / key).write_text(
        payload["tree"][0]["content"] if path == "git/trees" else json.dumps(payload)
    )
    reply({"sha": key})
if path in ("git/refs", "git/refs/heads/state/sample-workflow"):
    if path == "git/refs":
        assert method == "POST" and payload["ref"] == ref and not current
    else:
        assert method == "PATCH" and payload["force"] is False and current
    key = payload["sha"]
    assert json.loads((root / key).read_text())["parents"] == (
        [current] if current else []
    )
    board.write_text(key)
    reply({"object": {"sha": key}})
if path.startswith("issues/") and path.endswith("/comments") and method == "POST":
    if (root / "fail").exists():
        (root / "fail").rename(root / "injected")
        sys.exit(1)
    n = path.split("/")[1]
    i = issues[n]
    i["comments"] += 1
    note = {
        "id": 100000000000 + i["comments"],
        "user": owner,
        "issue_url": "issues/" + n,
        "body": payload["body"],
    }
    i["notes"].append(note)
    (root / "issues").write_text(json.dumps(issues))
    reply(note)
raise AssertionError(sys.argv)
