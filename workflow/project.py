"""Trusted configuration for a single isolated project; no Issue-supplied config."""
import re
from copy import deepcopy
from pathlib import Path
from studio.api import data, jsonfile, need, sha

class Project:
    def __init__(self, cfg):
        self.launch = self.rules = None
        self.cfg = deepcopy(cfg)
        self.model, self.scopes = self.cfg["model"], self.cfg["scopes"]
        self.owner, self.repository, self.work_prefix = cfg["owner"], cfg["repository"], cfg["work_prefix"]
        for field in ("project", "owner", "repository", "work_prefix"):
            need(isinstance(cfg[field], str) and cfg[field] and "\n" not in cfg[field], "CONFIG_" + field)
        need(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", cfg["repository"])
             and cfg["repository"].split("/")[0] == cfg["owner"], "CONFIG_REPOSITORY")
        need(re.fullmatch(r"work/[A-Za-z0-9_.-]+-", cfg["work_prefix"]), "CONFIG_WORK_PREFIX")
        need("workflow_v1" not in cfg or type(cfg["workflow_v1"]) is dict and bool(cfg["workflow_v1"]),"WORKFLOW_CONFIG")
        if self.workflow:
            need(not cfg.get("v2_compatible",False),"WORKFLOW_REQUIRES_NEW_STATE")
            w=self.workflow
            need(set(w)=={"perspectives","max_findings"} and type(w["perspectives"]) is list and 1<=len(w["perspectives"])<=8
                 and len(set(w["perspectives"]))==len(w["perspectives"])
                 and all(type(x) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,40}",x) for x in w["perspectives"])
                 and type(w["max_findings"]) is int and 1<=w["max_findings"]<=20,"WORKFLOW_CONFIG")
        from .quality import policy
        policy(self)
        need(type(cfg.get("quality_async_v1",False)) is bool and (not cfg.get("quality_async_v1") or cfg.get("quality_v1")),"QUALITY_ASYNC_CONFIG")
        need(not self.workflow or cfg.get("quality_v1"),"WORKFLOW_REQUIRES_QUALITY_POLICY")
        strategy=cfg["model"].get("strategy","whole_blend")
        need(strategy in ("whole_blend","typed_blender_v1","typed_exclusive_v1"),"UNSUPPORTED_MODEL_STRATEGY")
        s = cfg["scopes"]
        need(isinstance(s, dict) and (s or cfg["model"].get("dynamic_v1")) and all(isinstance(k, str) and k and isinstance(v, list)
             and v and all(isinstance(g, str) and g for g in v) for k, v in s.items()), "CONFIG_SCOPE")
        m = cfg["model"]
        need(Path(m["root"]).is_absolute(), "CONFIG_MODEL_ROOT")
        for field in ("seed_file", "candidate_directory"):
            p = Path(m[field])
            need(not p.is_absolute() and ".." not in p.parts and p.parts, "CONFIG_MODEL_PATH")
        need(type(cfg.get("v2_compatible", False)) is bool, "CONFIG_MIGRATION")
        if self.component:
            need(not self.hybrid or "whole_blend" not in s, "RESERVED_SCOPE")
            from adapters.blender_delta import validate_config
            validate_config(self)
            from adapters.dynamic_vertices import validate_policy
            validate_policy(self)
            need(not cfg.get("v2_compatible",False),"COMPONENT_REQUIRES_NEW_STATE")

    @property
    def workflow(self):return self.cfg.get("workflow_v1")

    @property
    def component(self):
        return self.model.get("strategy","whole_blend") in ("typed_blender_v1","typed_exclusive_v1")

    @property
    def hybrid(self):
        return self.model.get("strategy") == "typed_exclusive_v1"

    def whole(self, scope):
        return self.hybrid and scope == ["whole_blend"]

    @property
    def identity(self):
        # Capacity tuning does not rewrite history; incompatible project/lock/model policies do.
        # Absolute local directory can differ on a metadata-only research runner.
        policy = {k: v for k, v in self.cfg.items() if k not in
                  {"astra_retry_v1", "research_order_v1", "research_intake_v1", "capacity", "total_limit", "ready_backlog", "v2_compatible", "quality_async_v1", "work_routes_v1", "local_host_actors_v1", "durable_endpoints_v1", "migration_origins_v1", "direct_worker_v1"}}
        policy["model"] = {k: v for k, v in self.model.items() if k != "root"}
        return sha(data(policy))

    def branch(self, job):
        return self.work_prefix + job

    def scopes_list(self, value):
        if self.whole(value):
            return value
        need(type(value) is list and value and all(type(k) is str and k in self.scopes for k in value), "SCOPE")
        return sorted(set(value))


def load(path):
    path = Path(path)
    cfg = jsonfile(path)
    if cfg.get("format") == "serial-launch-v1":
        from .settings import combine
        return combine(path, cfg)
    return Project(cfg)
