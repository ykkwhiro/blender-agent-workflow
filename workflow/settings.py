"""Two trusted operator files. No issue data or live state is written here."""
import argparse
from copy import deepcopy
import json
from pathlib import Path

from studio.api import jsonfile, need
from .policy import validate
from .project import Project, load

FORMAT = "serial-launch-v1"


def combine(path, launch):
    required = {"format", "project_identity", "project_file", "model_root", "workspace", "actors"}
    need(required <= launch.keys() <= required | {"llms"} and launch["format"] == FORMAT,
         "LAUNCH_FIELDS")
    need(all(isinstance(launch[k], str) and launch[k].strip()
             for k in ("project_file", "model_root", "workspace"))
         and Path(launch["workspace"]).is_absolute(), "LAUNCH_PATH")
    doc = jsonfile(path.parent / launch["project_file"])
    need(set(doc) == {"config", "policy"}, "PROJECT_FIELDS")
    cfg, rules = doc["config"], doc["policy"]
    need("root" not in cfg["model"] and not {"actors", "project"}.intersection(rules),
         "DUPLICATE_SETTING")
    cfg["model"]["root"] = launch["model_root"]
    project = Project(cfg)
    need(launch["project_identity"] == project.identity, "PROJECT_MISMATCH")
    project.launch = launch
    project.rules = validate(dict(rules, project=project.identity, actors=launch["actors"]),
                             project.identity)
    llms = launch.get("llms", {})
    need(type(llms) is dict and all(a in launch["actors"] and isinstance(m, str)
         and m.strip() for a, m in llms.items()), "LAUNCH_LLMS")
    return project


def configure(project, args):
    if project.launch is None:
        return
    launch = project.launch
    role = launch["actors"].get(args.actor)
    need(role is not None, "LOCAL_ROLE_REQUIRED")
    stage = "issue" if role == "inspection" else role
    need(args.stage in (None, stage), "LOCAL_ROLE_REQUIRED")
    need(args.workspace in (None, launch["workspace"]), "DIRECT_WORKSPACE")
    args.stage, args.workspace = stage, launch["workspace"]
    # The trusted launcher must report the actual model independently.
    required = launch.get("llms", {}).get(args.actor)
    if required:
        need(args.launch_model == required, "LAUNCH_MODEL_MISMATCH")


def split(config, policy, workspace):
    cfg = deepcopy(config)
    project = Project(cfg)
    rules = validate(deepcopy(policy), project.identity)
    need(Path(workspace).is_absolute(), "LAUNCH_PATH")
    launch = dict(format=FORMAT, project_file="project.json", model_root=cfg["model"].pop("root"),
                  workspace=str(workspace), actors=rules.pop("actors"))
    launch["project_identity"] = rules.pop("project")
    return dict(config=cfg, policy=rules), launch


def export(config, workspace, dest):
    cfg = jsonfile(config)
    rules = jsonfile(Path(cfg["model"]["root"]) / "workflow_policy.json")
    doc, launch = split(cfg, rules, workspace)
    dest.mkdir(mode=0o700, exist_ok=False)
    for name, value in (("project.json", doc), ("launch-map.json", launch)):
        with (dest / name).open("x", encoding="utf-8") as out:
            json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
            out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Export serial settings to a new private directory")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--check", type=Path, help="Validate a launch map offline")
    source.add_argument("--config", type=Path, help="Legacy workflow config")
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.check:
        if args.workspace or args.out:
            parser.error("--check is read-only and takes no export options")
        project = load(args.check)
        need(project.launch is not None, "LAUNCH_MAP_REQUIRED")
        print("OK", project.identity)
    else:
        if not args.workspace or not args.out:
            parser.error("--config requires --workspace and --out")
        export(args.config, args.workspace, args.out)
