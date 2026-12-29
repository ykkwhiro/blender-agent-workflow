"""Canonical JSON and content identifiers shared by the controller and adapters."""

import hashlib
import json
from pathlib import Path


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def data(x):
    return json.dumps(
        x, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode()


def sha(x):
    return hashlib.sha256(x).hexdigest()


def digest(p):
    with Path(p).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def unique(pairs):
    result = dict(pairs)
    need(len(result) == len(pairs), "DUPLICATE_FIELD")
    return result


def jsonfile(p):
    return json.loads(Path(p).read_bytes(), object_pairs_hook=unique)


def save(p, value):
    Path(p).write_bytes(data(value) + b"\n")
