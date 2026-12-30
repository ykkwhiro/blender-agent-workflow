"""An orphan ref serializes trusted project-state writers. Issues carry records."""

import base64
import json
import subprocess
import os
import tempfile
from pathlib import Path

from . import basis
from .api import data, need, sha, unique, digest, jsonfile
from .project import load

DEFAULT = load()
# compatibility names for the previous rehearsal clients
OWNER, REPO, REF, MARK = DEFAULT.owner, DEFAULT.repository, DEFAULT.state_ref, DEFAULT.record_marker
FILE = "queue.json"


def initial(project=DEFAULT):
    board = {
        "version": 3,
        "project": project.identity,
        "basis": project.model["seed"].copy(),
        "seq": 0,
        "active": {},
        "heads": {},
        "pending": None,
    }
    from .inspection_flow import append_events
    append_events(board,project,board["basis"])
    return board


def encode(row, project=DEFAULT):
    return (
        project.record_marker + "\n" + project.record_label + " • "
        + row["event"] + " / " + row["state"] + "\n\n```json\n"
        + data(row).decode() + "\n```"
    )


def decode(body, project=DEFAULT):
    row = json.loads(body.split("\n")[4], object_pairs_hook=unique)
    need(encode(row, project) == body, "BAD_RECORD")
    return row


class GitHub:
    def __init__(self, live=False, project=DEFAULT):
        self.live = live
        self.project = project
        self.model = basis.ModelBasis(project)

    def api(self, endpoint, method="GET", payload=None):
        need(method == "GET" or self.live, "READ_ONLY")
        args = [
            "gh",
            "api",
            "--hostname",
            "github.com",
            "--method",
            method,
            ("user" if endpoint == "user" else f"repos/{self.project.repository}/{endpoint}".rstrip("/")),
        ]
        if payload is not None:
            args.extend(["--input", "-"])
        res = subprocess.run(
            args,
            check=False,
            capture_output=True,
            input=data(payload) if payload is not None else None,
            timeout=35,
        )
        if res.returncode:
            if method == "GET":
                raise ValueError("GITHUB_READ_FAILED " + endpoint)
            raise ValueError(
                "WRITE_CONFLICT_OR_UNKNOWN " + endpoint + "; inspect queue before retry"
            )
        return json.loads(res.stdout)

    def pages(self, path):
        # gh 2.46 does not support --slurp.
        page = 1
        while True:
            batch = self.api(
                f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}"
            )
            need(isinstance(batch, list), "BAD_PAGE")
            yield from batch
            if len(batch) < 100:
                return
            page += 1

    def state_blob(self, rev):
        blob = self.api(f"contents/{FILE}?ref={rev}")
        if blob.get("encoding") == "none":
            # GitHub contents may withhold the bytes of a large state file.
            blob = self.api("git/blobs/" + blob["sha"])
        board = json.loads(base64.b64decode(blob["content"]), object_pairs_hook=unique)
        if board["version"] == 4:
            from .ledger import witness
            witness(self, rev, board)
        return board

    def board(self):
        refs = self.api("git/matching-refs/" + self.project.state_ref)
        rev = next(
            (r["object"]["sha"] for r in refs if r["ref"] == "refs/" + self.project.state_ref), None
        )
        from .ledger import acknowledged
        if not rev:
            acknowledged(self)
            return None, initial(self.project)
        board = self.state_blob(rev)
        need(board["version"] in (2, 3, 4), "BAD_BOARD")
        acknowledged(self, rev, board)
        return rev, board

    def origin_ref(self,ref):
        rows=self.api("git/matching-refs/"+ref)
        exact=[r["object"]["sha"] for r in rows if r["ref"]=="refs/"+ref]
        need(len(exact)==1,"MIGRATION_ORIGIN_SOURCE_REF")
        return exact[0]

    def state_history(self, revision):
        """Read exact unmerged state chain; never accept caller proof."""
        import re
        seen=set()
        while revision is not None:
            need(type(revision) is str and re.fullmatch("[a-f0-9]{40}",revision)
                 and revision not in seen,"REPAIR_HISTORY_REF")
            seen.add(revision)
            commit=self.api("git/commits/"+revision)
            need(commit["sha"]==revision and type(commit["parents"]) is list
                 and len(commit["parents"])<=1,"REPAIR_HISTORY_COMMIT")
            parent=commit["parents"][0]["sha"] if commit["parents"] else None
            need(not commit["parents"] or type(parent) is str and re.fullmatch("[a-f0-9]{40}",parent),
                 "REPAIR_HISTORY_PARENT")
            board=self.state_blob(revision)
            yield revision,board,parent
            revision=parent

    def snapshot(self, *, _retry=True):
        rev, board = self.board()
        self._observed_board = board
        issues = {
            str(i["number"]): dict(i, notes=[])
            for i in self.pages("issues?state=all")
            if "pull_request" not in i
        }
        for note in self.pages("issues/comments"):
            n = note["issue_url"].rsplit("/", 1)[1]
            if n in issues:
                issues[n]["notes"].append(note)
        for issue in issues.values():
            if _retry and board["version"] == 4 and issue["comments"] != len(issue["notes"]):
                return self.snapshot(_retry=False)
            need(
                len({n["id"] for n in issue["notes"]})
                == issue["comments"]
                == len(issue["notes"]),
                "SNAPSHOT_CHANGED",
            )
        return rev, board, issues

    def authorize(self):
        need(self.live and self.api("user")["login"] == self.project.owner, "OWNER_REQUIRED")
        repo = self.api("")
        need(
            repo["full_name"] == self.project.repository
            and repo["private"]
            and repo["permissions"]["push"],
            "PRIVATE_REPO_REQUIRED",
        )

    def verify_input(self, n, source, base, *, metadata_only=False):
        self.model.verify_source(self.api, base, metadata_only=metadata_only)
        current = self.api("issues/" + n)
        board = getattr(self, "_observed_board", {})
        if board.get("version") == 4 and current.get("comments") != source.get("comments"):
            from .ledger import inputs
            _, fresh, issues = self.snapshot()
            need(fresh == board and n in issues and issues[n]["comments"] > source["comments"]
                 and data(inputs({n:source}, board, self.project, {n})) ==
                     data(inputs(issues, board, self.project, {n})), "SNAPSHOT_CHANGED")
            return
        for key in (
            "title",
            "body",
            "state",
            "locked",
            "assignees",
            "labels",
            "comments",
            "updated_at",
        ):
            need(current.get(key) == source.get(key), "SNAPSHOT_CHANGED")

    def quality_capture(self,job,base,candidate):
        from .quality import capture
        return capture(self.project,job,base,candidate)

    def verify_candidate(self, candidate, base):
        self.model.verify_source(self.api, candidate, base)

    def delta(self):
        from adapters.blender_delta import Delta
        need(self.project.component,"COMPONENT_ADAPTER_REQUIRED")
        return Delta(self.project,self.model)

    def dynamic(self):
        from adapters.dynamic_vertices import Dynamic
        return Dynamic(self.project,self.model)
    def patch_path(self,h):
        need(isinstance(h,str) and len(h)==64 and all(c in "0123456789abcdef" for c in h),"PATCH_HASH")
        folder=self.model.root / "delta-patches"
        folder.mkdir(mode=0o700,exist_ok=True)
        need(folder.resolve()==folder,"PATCH_PATH")
        return folder / (h+".json")

    def store_patch(self,base,scope,patch,dynamic_plan=None):
        if dynamic_plan is not None:self.dynamic().validate(base,dynamic_plan,patch)
        else:self.delta().validate(base,scope,patch)
        raw=data(patch); h=sha(raw); path=self.patch_path(h)
        try:
            with os.fdopen(os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600),"wb") as f:
                f.write(raw)
        except FileExistsError:
            pass
        need(path.resolve()==path and digest(path)==h,"PATCH_STORAGE")
        return h

    def load_patch(self,h):
        path=self.patch_path(h)
        need(path.resolve()==path and digest(path)==h,"PATCH_HASH")
        return jsonfile(path)

    def stage_component(self,latest,row,review_job):
        """Stage a private integration candidate, not a promoted baseline.
        CAS may leave an orphaned candidate; it cannot change current model.
        """
        patch=self.load_patch(row["patch_sha256"])
        self.model.verify_source(self.api,latest)
        self.model.verify_source(self.api,row["worker_basis"])
        folder=self.model.root / self.project.model["candidate_directory"]
        folder.mkdir(mode=0o700,exist_ok=True)
        need(folder.resolve()==folder,"MODEL_PATH")
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            dest=Path(tmp)/"candidate.blend"
            receipt=self.dynamic().apply(row["worker_basis"],latest,row["dynamic"],patch,dest) if row.get("dynamic") else self.delta().apply(row["worker_basis"],latest,row["scope"],patch,dest)
            provenance={"base":latest,"worker_basis":row["worker_basis"],"patch_sha256":row["patch_sha256"],"receipt":receipt}
            parent=self.api("git/commits/"+latest["commit"])
            tree=self.api("git/trees","POST",{"base_tree":parent["tree"]["sha"],"tree":[{"path":".collab/candidates/"+review_job+".json","mode":"100644","type":"blob","content":data(provenance).decode()}]})
            commit=self.api("git/commits","POST",{"message":"Component integration "+review_job,"tree":tree["sha"],"parents":[latest["commit"]]})["sha"]
            pointer={"commit":commit,"branch":self.project.branch(review_job),"model_sha256":receipt["sha256"]}
            out=self.model.path(pointer)
            need(not out.exists(),"MODEL_EXISTS")
            os.link(dest,out)
            self.model.verify_file(pointer)
            ack=self.api("git/refs","POST",{"ref":"refs/heads/"+pointer["branch"],"sha":commit})
            need(ack["object"]["sha"]==commit,"UNCERTAIN_CANDIDATE")
            self.verify_candidate(pointer,latest)
            return pointer

    def commit(self, previous, board):
        if board["version"] == 4:
            self.authorize()
            need(previous and board["project"] == self.project.identity, "LEDGER_PARENT")
        # Two concurrent claims create sibling commits. Only one can fast-forward.
        tree = self.api(
            "git/trees",
            "POST",
            {
                "tree": [
                    {
                        "path": FILE,
                        "mode": "100644",
                        "type": "blob",
                        "content": data(board).decode(),
                    }
                ]
            },
        )
        commit = self.api(
            "git/commits",
            "POST",
            {
                "message": f"{self.project.record_label} dispatch {board['seq']}",
                "tree": tree["sha"],
                "parents": [previous] if previous else [],
            },
        )
        tip = commit["sha"]
        entry=board.get("basis_review_v1")
        if board["version"]==4 or (entry and entry.get("repair_seq",entry["seq"])==board["seq"]):
            from .ledger import witness
            witness(self, tip, board, write=True)
        if previous:
            ack = self.api("git/refs/" + self.project.state_ref, "PATCH", {"sha": tip, "force": False})
        else:
            ack = self.api("git/refs", "POST", {"ref": "refs/" + self.project.state_ref, "sha": tip})
        need(ack["object"]["sha"] == tip, "UNCERTAIN_CLAIM")
        if board["version"] == 4:
            from .ledger import acknowledged
            acknowledged(self, tip, board, publish=True)
        return tip

    def create_issue(self,title,body):
        ack=self.api("issues","POST",{"title":title,"body":body})
        need(ack["title"]==title and ack["body"]==body and ack["user"]["login"]==self.project.owner,"UNCERTAIN_ISSUE_CREATE")
        return str(ack["number"])

    def post(self, n, body):
        ack = self.api("issues/" + n + "/comments", "POST", {"body": body})
        need(ack["user"]["login"] == self.project.owner and ack["body"] == body, "UNCERTAIN_COMMENT")


def read_records(board, issues, project=DEFAULT):
    if board["version"] == 4:
        from .ledger import read
        return read(board, issues, project)
    rows = {}
    missing = None
    for n, h in board["heads"].items():
        need(n in issues, "ISSUE_MISSING")
        body = next(
            (
                c["body"]
                for c in issues[n]["notes"]
                if (c.get("user") or {}).get("login") == project.owner
                and sha(c["body"].encode()) == h
            ),
            None,
        )
        if not body:
            p = board["pending"]
            need(
                p and p["issue"] == n and sha(p["body"].encode()) == h,
                "RECORD_MISSING " + n,
            )
            missing = p
            body = p["body"]
        rows[n] = decode(body, project)
        need(rows[n]["issue"] == n, "RECORD_MISMATCH")
    return rows, missing

