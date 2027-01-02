"""Offline setup and baseline photography for the data-only pose adapter."""

import argparse
import re
import shutil
import sys
from pathlib import Path

from adapters.pose_capture.render_adapter import manifest, verify
from studio.api import data, digest, jsonfile, need
from .basis import ModelBasis
from .project import load
from .quality import adapter_files, check_reference, policy, trusted_render


def views(conditions):
    result = {}
    for c in conditions:
        item = c["adapter_input"]
        key = item["view"]
        need(
            re.fullmatch(r"[A-Za-z0-9_-]+", key) and item["lamp"] in ("posed", "rake"),
            "KIT_VIEW",
        )
        check_reference(c)
        need(
            result.setdefault(key, c["reference_sha256"]) == c["reference_sha256"],
            "KIT_VIEW_REFERENCE",
        )
    return result


def prepare(config, source, profile, dest):
    """Create a new offline installation. Never edit a live pointer or policy."""
    project = load(config)
    q = policy(project)
    model = ModelBasis(project)
    base = jsonfile(source / "basis.json")
    model.verify_file(base)
    verify(source, base)
    layout = jsonfile(profile)
    need(
        set(layout)
        == {
            "mesh",
            "margin",
            "attachments",
            "curves",
            "prefixes",
            "follow",
            "moving",
            "tint",
            "resource_count",
            "width",
            "side_light",
            "trace_x",
            "trace_y",
            "trace_z",
            "groups",
        },
        "KIT_PROFILE",
    )
    rig = jsonfile(source / "rig.json")
    files = ["rig.json", "basis.json", "groups.npz"]
    hashes = jsonfile(source / "registry.json")["files"]
    for view, expected in views(q["conditions"]).items():
        ref = f"ref-{view}.png"
        need(digest(source / ref) == expected, "KIT_REFERENCE")
        need({"camera", "posed", "rake"} <= rig[view].keys(), "KIT_RIG")
        files.extend([ref, f"{view}-posed.npy"])
    dest.mkdir(mode=0o700)
    registry = dest / "kits"
    kit = registry / base["commit"]
    kit.mkdir(parents=True)
    for name in files:
        shutil.copyfile(source / name, kit / name)
        need(digest(kit / name) == hashes[name], "KIT_COPY_CHANGED")
    verify(source, base)
    (kit / "profile.json").write_bytes(data(layout))
    (kit / "registry.json").write_bytes(data(dict(pointer=base, files=manifest(kit))))
    verify(kit, base)
    # Keep the read-only baseline separate from production review evidence.
    snapshot = dest / "store" / model.path(base).relative_to(model.root)
    snapshot.parent.mkdir(parents=True)
    shutil.copyfile(model.path(base), snapshot)
    snapshot.chmod(0o400)
    project.model["root"] = str(dest / "store")
    ModelBasis(project).verify_file(base)
    for c in q["conditions"]:
        c["reference"] = str(kit / ("ref-" + c["adapter_input"]["view"] + ".png"))
        check_reference(c)
    scripts = Path(__file__).resolve().parents[1] / "adapters" / "pose_capture"
    path = dest / "config.json"
    q["adapter"] = dict(
        argv=[
            sys.executable,
            "-B",
            str(scripts / "render_adapter.py"),
            "--config",
            str(path),
            "--registry",
            str(registry),
        ],
        files=[
            dict(path=str(p), sha256=digest(p))
            for p in [
                *sorted(scripts.glob("*.py")),
                kit / "registry.json",
                kit / "profile.json",
            ]
        ],
        timeout_s=600,
    )
    adapter_files(policy(project))
    with path.open("xb") as f:
        f.write(data(project.cfg))
    return path


def baseline(config, job):
    need(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", job), "CAPTURE_JOB")
    project = load(config)
    q = policy(project)
    model = ModelBasis(project)
    root = config.parent
    need(
        model.root == root / "store"
        and not (model.root / "project_current.json").exists(),
        "OFFLINE_ONLY",
    )
    kits = list((root / "kits").glob("*/basis.json"))
    need(len(kits) == 1, "ONE_BASELINE_REQUIRED")
    base = jsonfile(kits[0])
    verify(kits[0].parent, base)
    model.verify_file(base)
    adapter_files(q)
    dest = model.root / "review-evidence" / job
    need(dest.resolve() == dest, "QUALITY_PATH")
    dest.mkdir(mode=0o700, parents=True)
    for c in q["conditions"]:
        check_reference(c)
        name = c["name"]
        image = trusted_render(
            project, q, c, base, base, base, job, "basis", dest / (name + ".png"), None
        )
        (dest / (name + ".json")).write_bytes(
            data(dict(model=base, condition=c, **image))
        )
        print(name, image["sha256"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="command")
    setup = sub.add_parser("prepare")
    for key in ("config", "source", "profile", "dest"):
        setup.add_argument(key, type=Path)
    shoot = sub.add_parser("baseline")
    shoot.add_argument("config", type=Path)
    shoot.add_argument("job")
    args = parser.parse_args()
    if args.command == "prepare":
        print(
            prepare(
                args.config, args.source.resolve(), args.profile, args.dest.resolve()
            )
        )
    else:
        baseline(args.config.resolve(), args.job)


if __name__ == "__main__":
    main()
