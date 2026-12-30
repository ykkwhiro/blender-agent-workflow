"""Build the five native registrations for a trusted component project."""
import argparse
import json
import os
from pathlib import Path

from studio import durable, work_routes
from studio.api import data, jsonfile, need
from studio.project import Project

ROLES = {"issue": "inspection", "research": "research", "plan": "research",
         "edit": "worker", "review": "review"}


def roster(project_id, actors):
    need(durable.digest(project_id) and type(actors) is dict and set(actors) == set(ROLES)
         and all(durable.ident(a) and len(a) <= 125 and a != "inspection"
                 and not a.startswith("durable-") for a in actors.values())
         and len(set(actors.values())) == len(ROLES), "FIVE_DISTINCT_NATIVE_ACTORS")
    result = {}
    for stage, role in ROLES.items():
        actor = actors[stage]
        entry = dict(mode="native", project=project_id, thread=actor, role=role,
                     enabled=True, **work_routes.formats(role))
        if role == "research":
            entry["stages"] = [stage]
        result[actor] = entry
    return result


def configure(config, actors):
    project = Project(config)
    need(project.workflow and project.component, "COMPONENT_WORKFLOW_REQUIRED")
    cfg = project.cfg
    routes = roster(project.identity, actors)
    endpoints = durable.endpoints(project)
    need(not (set(routes) & (set(endpoints) | {e["thread"] for e in endpoints.values()})),
         "WORKER_ENDPOINT_COLLISION")
    cfg.update(research_intake_v1=True, work_routes_v1=routes)
    configured = Project(cfg)
    need(configured.identity == project.identity, "PROJECT_CHANGED")
    return cfg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--actors", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    cfg = configure(jsonfile(args.config), jsonfile(args.actors))
    # Never replace an installed configuration or publish private actor names.
    with os.fdopen(os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        out.write(data(cfg))
    print(json.dumps(dict(configured=len(cfg["work_routes_v1"]), started=False)))


if __name__ == "__main__":
    main()
