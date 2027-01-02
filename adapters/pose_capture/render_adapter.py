"""Trusted host CLI (argv contains only administrator paths). Read JSON stdin."""

import re
import argparse
import fcntl
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

A = Path(__file__).resolve().parent
sys.path.insert(0, str(A.parents[1]))
from studio.api import data, digest, need, jsonfile, sha, unique
from workflow.project import load
from workflow.basis import ModelBasis


def manifest(kit):
    paths = [
        p for p in sorted(kit.iterdir()) if p.is_file() and p.name != "registry.json"
    ]
    need(all(not p.is_symlink() for p in kit.iterdir()), "KIT_SYMLINK")
    return {p.name: digest(p) for p in paths}


def verify(kit, pointer):
    need(kit.is_dir() and kit.resolve() == kit, "KIT_REGISTRY_PATH")
    record = jsonfile(kit / "registry.json")
    need(
        record["pointer"] == pointer
        and record["files"] == manifest(kit)
        and jsonfile(kit / "basis.json") == pointer,
        "KIT_REGISTRY_HASH",
    )


def invoke(script, request):
    with tempfile.TemporaryDirectory() as t:
        f = Path(t) / "request.json"
        f.write_bytes(data(request))
        p = subprocess.run(
            [
                "blender",
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "-t",
                "4",
                "--python-exit-code",
                "2",
                "-P",
                str(A / script),
                "--",
                str(f),
            ],
            capture_output=True,
            timeout=480,
        )
        need(
            p.returncode == 0,
            "PRIVATE_CAPTURE_FAILED "
            + p.stdout.decode(errors="replace")[-800:]
            + p.stderr.decode(errors="replace")[-1500:],
        )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--registry", required=True)
    a = ap.parse_args()
    project = load(a.config)
    model = ModelBasis(project)
    root = Path(a.registry)
    need(root.is_absolute() and root.resolve() == root, "KIT_REGISTRY_PATH")
    x = json.load(sys.stdin, object_pairs_hook=unique)
    need(
        x["contract_version"] == 1 and x["label"] in ("basis", "candidate"),
        "CAPTURE_CONTRACT",
    )
    need(re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", x["job"]), "CAPTURE_JOB")
    need(x["condition"] in project.cfg["quality_v1"]["conditions"], "CAPTURE_CONDITION")
    p = x[x["label"]]
    need(p == x["model"] and model.path(p) == Path(x["model_file"]), "CAPTURE_POINTER")
    model.verify_file(x["basis"])
    model.verify_file(p)
    c = x["condition"]
    need(
        x["condition_sha256"] == sha(data(c))
        and digest(c["reference"]) == x["reference_sha256"] == c["reference_sha256"],
        "CAPTURE_REFERENCE",
    )
    view = c["adapter_input"]["view"]
    need(
        re.fullmatch(r"[A-Za-z0-9_-]+", view)
        and c["adapter_input"]["lamp"] in ("posed", "rake"),
        "KIT_VIEW",
    )
    out = Path(x["output"])
    need(
        out.is_absolute()
        and not out.exists()
        and out.resolve() == out
        and out.is_relative_to(model.root / "review-evidence" / x["job"]),
        "CAPTURE_OUTPUT",
    )
    basekit = root / x["basis"]["commit"]
    kit = root / p["commit"]
    views = sorted(
        {c["adapter_input"]["view"] for c in project.cfg["quality_v1"]["conditions"]}
    )
    need(all(re.fullmatch(r"[A-Za-z0-9_-]+", v) for v in views), "KIT_VIEW")
    with (root / "registry.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        verify(basekit, x["basis"])
        if not kit.exists():
            need(x["label"] == "candidate", "KIT_BASIS_REQUIRED")
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                dest = Path(tmp) / "kit"
                invoke(
                    "derive_kit.py",
                    dict(
                        views=views,
                        basis=x["basis"],
                        candidate=p,
                        basis_file=str(model.path(x["basis"])),
                        candidate_file=str(model.path(p)),
                        basis_kit=str(basekit),
                        output=str(dest),
                    ),
                )
                (dest / "registry.json").write_bytes(
                    data({"pointer": p, "files": manifest(dest)})
                )
                os.rename(dest, kit)
        verify(kit, p)
    with tempfile.TemporaryDirectory() as t:
        capture = Path(t) / "capture.json"
        invoke("shoot_one.py", dict(kit=str(kit), request=x, capture=str(capture)))
        meta = jsonfile(capture)
    verify(kit, p)
    model.verify_file(p)
    need(
        out.is_file() and digest(c["reference"]) == x["reference_sha256"],
        "CAPTURE_FAILED",
    )
    print(
        data(
            dict(
                contract_version=1,
                ok=True,
                model=p,
                condition_sha256=x["condition_sha256"],
                reference_sha256=x["reference_sha256"],
                output=str(out),
                image_sha256=digest(out),
                capture=meta,
            )
        ).decode()
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as ex:
        print(str(ex), file=sys.stderr)
        sys.exit(2)
