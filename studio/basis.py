"""Private immutable Blender snapshots; project configuration selects storage."""
import hashlib
import os
import re
import stat
from pathlib import Path
from urllib.parse import quote

from .api import need
from .project import load

DEFAULT = load()
PRIVATE = Path(DEFAULT.model["root"])
SEED = DEFAULT.model["seed"].copy()


class ModelBasis:
    def __init__(self, project):
        self.project = project
        self.root = Path(project.model["root"])
        self.seed = project.model["seed"].copy()

    def validate(self, p):
        need(type(p) is dict and p.keys() == self.seed.keys() and
             all(isinstance(v, str) for v in p.values()), "INVALID_POINTER")
        need(set(self.seed) == {"commit", "branch", "model_sha256"} and
             re.fullmatch("[a-f0-9]{40}", p["commit"]) and
             re.fullmatch("[a-f0-9]{64}", p["model_sha256"]), "INVALID_DIGEST")
        need(p == self.seed or re.fullmatch(re.escape(self.project.work_prefix) + "[a-f0-9]{32}",
             p["branch"]), "INVALID_BRANCH")
        return p

    def proposed(self, p, base, job):
        self.validate(p)
        self.validate(base)
        need(p["branch"] == self.project.branch(job), "WRONG_BRANCH")
        need(all(p[k] != base[k] for k in self.seed), "NO_NEW_CANDIDATE")
        return p

    def path(self,p):
        self.validate(p)
        return self.root / (self.project.model["seed_file"] if p == self.seed
                            else self.project.model["candidate_directory"] + "/" + p["commit"] + ".blend")

    def verify_file(self, p):
        path = self.path(p)
        try:
            need(path.resolve(strict=True) == path, "MODEL_PATH")
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
                before = os.fstat(f.fileno())
                need(stat.S_ISREG(before.st_mode) and before.st_size > 12, "MODEL_FILE")
                need(f.read(12).startswith((b"BLENDER", b"\x28\xb5\x2f\xfd", b"\x1f\x8b")), "MODEL_HEADER")
                f.seek(0)
                need(hashlib.file_digest(f, "sha256").hexdigest() == p["model_sha256"], "MODEL_HASH")
                after = path.stat(follow_symlinks=False)
                need(os.path.samestat(before, after) and before.st_ctime_ns == after.st_ctime_ns,
                     "MODEL_CHANGED")
        except OSError:
            raise ValueError("MODEL_UNAVAILABLE") from None

    def verify_source(self, api, p, base=None, *, metadata_only=False):
        self.validate(p)
        if base is not None:
            self.validate(base)
            result = api("compare/" + base["commit"] + "..." + p["commit"] + "?per_page=1")
            need(result["status"] == "ahead" and result["merge_base_commit"]["sha"] == base["commit"],
                 "NOT_DESCENDANT")
        remote = api("branches/" + quote(p["branch"], safe=""))
        need(remote["name"] == p["branch"] and remote["commit"]["sha"] == p["commit"], "BRANCH_CHANGED")
        if not metadata_only:
            self.verify_file(p)


# Kept for offline legacy tests and existing model clients; new dispatcher injects ModelBasis.
def _legacy():
    out = ModelBasis(DEFAULT)
    out.root, out.seed = PRIVATE, SEED
    return out


def validate(p):
    return _legacy().validate(p)


def proposed(p, base, job):
    return _legacy().proposed(p, base, job)


def verify_file(p):
    return _legacy().verify_file(p)


def verify_source(api, p, base=None):
    return _legacy().verify_source(api, p, base)
