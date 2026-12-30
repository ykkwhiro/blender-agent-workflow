"""Trusted configuration for a single isolated project; no Issue-supplied config."""
import re
from copy import deepcopy
from pathlib import Path
from .api import data, jsonfile, need, sha

ROLES = ("research", "worker", "review")
WORKFLOW_ROLES = ROLES + ("inspection", "screen")
DEFAULT_PATH = Path(__file__).resolve().parents[1] / "config" / "example-whole.json"


class Project:
    def __init__(self, cfg):
        self.cfg = deepcopy(cfg)
        for field in ("project", "owner", "repository", "state_ref", "record_marker",
                      "record_label", "ticket_prefix", "work_prefix", "condition_pattern"):
            v = cfg[field]
            need(isinstance(v, str) and v and "\n" not in v and "\r" not in v, "CONFIG_" + field)
        need(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", cfg["repository"])
             and cfg["repository"].split("/")[0] == cfg["owner"], "CONFIG_REPOSITORY")
        need(re.fullmatch(r"heads/state/[A-Za-z0-9_.-]+", cfg["state_ref"]), "CONFIG_STATE_REF")
        need(re.fullmatch(r"<!-- [A-Za-z0-9_.:-]+ -->", cfg["record_marker"]), "CONFIG_MARKER")
        need(re.fullmatch(r"[A-Za-z0-9_.-]+", cfg["ticket_prefix"]), "CONFIG_TICKET_PREFIX")
        need(re.fullmatch(r"work/[A-Za-z0-9_.-]+-", cfg["work_prefix"]), "CONFIG_WORK_PREFIX")
        re.compile(cfg["condition_pattern"])
        p = cfg["priorities"]
        need(isinstance(p, dict) and p and all(isinstance(k, str) and k and type(v) is int
             and v > 0 for k, v in p.items()), "CONFIG_PRIORITY")
        c = cfg["capacity"]
        need(set(c) == set(self.roles) and all(type(v) is int and 1 <= v <= 32 for v in c.values()),
             "CONFIG_CAPACITY")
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
        need(c["review"]==1,"SINGLE_INTEGRATION_REVIEW_LANE")
        if strategy=="whole_blend":
            need(c["worker"]==1,"WHOLE_MODEL_REQUIRES_SINGLE_WORKER_AND_REVIEWER")
        need(type(cfg["total_limit"]) is int and 1 <= cfg["total_limit"] <= sum(c.values()),
             "CONFIG_TOTAL")
        need(type(cfg["ready_backlog"]) is int and cfg["ready_backlog"] >= c["research"],
             "CONFIG_BACKLOG")
        w = cfg["worker_ids"]
        need(isinstance(w, list) and len(w) == c["worker"] and all(isinstance(i,str) and i for i in w) and len(set(w))==len(w), "CONFIG_WORKER")
        s = cfg["scopes"]
        need(isinstance(s, dict) and (s or cfg["model"].get("dynamic_v1")) and all(isinstance(k, str) and k and isinstance(v, list)
             and v and all(isinstance(g, str) and g for g in v) for k, v in s.items()), "CONFIG_SCOPE")
        from .durable import endpoints,origins
        endpoints(self);origins(self)
        need(type(cfg.get("direct_worker_v1",False)) is bool and (not cfg.get("direct_worker_v1") or self.workflow),"DIRECT_WORKER_CONFIG")
        need(type(cfg.get("research_intake_v1", False)) is bool and
             (not cfg.get("research_intake_v1") or self.workflow and self.component), "RESEARCH_INTAKE_CONFIG")
        need(type(cfg.get("astra_retry_v1",False)) is bool and
             (not cfg.get("astra_retry_v1") or cfg.get("research_intake_v1")), "ASTRA_RETRY_CONFIG")
        order = cfg.get("research_order_v1", [])
        need(type(order) is list and all(type(n) is str and re.fullmatch("[1-9][0-9]*",n) for n in order)
             and len(set(order)) == len(order) and (not order or cfg.get("research_intake_v1")),
             "RESEARCH_ORDER_CONFIG")
        if cfg.get("direct_worker_v1"):
            need(not any(e["role"]=="worker" and e["enabled"] for e in endpoints(self).values()),"DIRECT_WORKER_DURABLE_CONTINUATION_NOT_CONNECTED")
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
    def roles(self):return WORKFLOW_ROLES if self.workflow else ROLES

    @property
    def component(self):
        return self.model.get("strategy","whole_blend") in ("typed_blender_v1","typed_exclusive_v1")

    @property
    def hybrid(self):
        return self.model.get("strategy") == "typed_exclusive_v1"

    def whole(self, scope):
        return self.hybrid and scope == ["whole_blend"]

    def recorded_resources(self,scope):
        # Point lists may span thousands of vertices; persist compact resource
        # selectors, reconstruct the full conflict set from trusted config.
        if self.component:
            return [k for k in self.resources_for(scope) if not k.startswith("point:")]
        return self.resources_for(scope)

    def resources_for(self, scope):
        if self.component:
            from adapters.blender_delta import locks
            if self.whole(scope):
                # This conflicts with every nonempty declared reservation.
                return ["model:exclusive"] + locks(self, list(self.scopes))
            return locks(self,scope)
        return sorted({"param:"+k for k in scope}|{"group:"+x for k in scope for x in self.scopes[k]})

    def __getattr__(self, k):
        try:
            return self.cfg[k]
        except KeyError:
            raise AttributeError(k) from None

    @property
    def controller_config(self):
        return {"workers": self.worker_ids,
                "ticket_pattern": re.escape(self.ticket_prefix) + r"[A-Za-z0-9_-]{1,60}",
                "priority_ranks": list(self.priorities.values()), "parameters": {
            k: {"locks": v} for k, v in self.scopes.items()}}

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

    def ticket(self, issue):
        return self.ticket_prefix + issue

    def scopes_list(self, value):
        if self.whole(value):
            return value
        need(type(value) is list and value and all(type(k) is str and k in self.scopes for k in value), "SCOPE")
        return sorted(set(value))


def prepared_migration_config(source,cfg):
    """Read-only config preparers may change project identity, not actors.
    Existing publication verifies this same endpoint-only identity rebinding
    through durable.migration_config; no state/history or credentials copied
    out of the supplied private config.
    """
    from .durable import migration_config
    out=deepcopy(cfg);old=source.cfg.get("durable_endpoints_v1")
    need(out.get("durable_endpoints_v1")==old,"DURABLE_MIGRATION_ENDPOINT_CHANGED")
    if old is not None:
        bare=deepcopy(out);bare.pop("durable_endpoints_v1")
        identity=Project(bare).identity
        out["durable_endpoints_v1"]={actor:dict(e,project=identity) for actor,e in old.items()}
    target=Project(out)
    migration_config(source,target,deepcopy(out))
    return target.cfg

def load(path=DEFAULT_PATH):
    return Project(jsonfile(Path(path)))
