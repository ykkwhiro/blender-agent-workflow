"""Inputs supplied by the trusted single writer, outside the Work handoff."""
from studio.api import jsonfile, need
from .transition import ROLES

MODEL = "gpt-6.3-astra"


def policy(client):
    if client.project.rules is not None:
        return client.project.rules
    return validate(jsonfile(client.model.root / "workflow_policy.json"), client.project.identity)


def validate(cfg, identity):
    need(cfg["project"] == identity and cfg["instructions"].strip(), "PROJECT_POLICY")
    need(isinstance(cfg["actors"], dict) and all(k and v in ROLES for k,v in cfg["actors"].items()),
         "ACTOR_POLICY")
    need(all(isinstance(n,str) and n.isdecimal() for n in cfg.get("astra_only", [])), "ASTRA_ISSUE")
    for k in ("scopes", "operation_types"):
        need(type(cfg[k]) is list and all(type(v) is str and v for v in cfg[k]), "EDIT_POLICY")
    return cfg


def allowed(cfg, plan):
    for k in ("scope", "operation_types"):
        need(type(plan[k]) is list and plan[k] and set(plan[k]) <= set(cfg["scopes" if k=="scope" else k]),
             "CONSULT_OWNER")
