"""Serial Blender work. Reuse private patch storage, selectors, rendering and readback."""

from . import quality, ticket_links
from studio.api import data, digest, need, sha
from .whole_probe import pre_review


def materials(client, issue, corrections):
    brief = ticket_links.ticket(ticket_links.sections(issue["body"]), corrections) or {}
    files = {}
    for link in brief.get("links", []):
        path = ticket_links.local_path(link)
        files[link] = digest(ticket_links.file(client, path))
    # A link is not permission to expand a second ticket or its history.
    need(not brief.get("references"), "EXPLICIT_ARTIFACT_REQUIRED")
    return dict(files=files, acceptance=brief.get("acceptance", ""))


def footprint(client, base, plan):
    project = client.project
    types = plan["operation_types"]
    need(type(types) is list and types, "OPERATION_TYPES")
    if plan["scope"] == ["dynamic_vertices"]:
        dynamic = client.dynamic().prepare(base, plan["vertex_request"])
        need(types == [dynamic["request"]["type"]], "DYNAMIC_TYPE")
        fingerprint = sha(data({k:v for k,v in dynamic.items() if k != "basis"}))
        need(plan.get("geometry", fingerprint) == fingerprint, "DYNAMIC_PLAN_STALE")
        return dynamic, fingerprint
    scope = project.scopes_list(plan["scope"])
    if project.whole(scope):
        need(types == ["whole_blend"], "WHOLE_TYPE")
    else:
        need(project.component and set(types) <= {
            project.model["resources"][r]["type"] for k in scope for r in project.scopes[k]},
            "SCOPE_TYPE")
    return None, None


def verify(client, artifact):
    base, candidate = artifact["basis"], artifact["candidate"]
    client.model.proposed(candidate, base, artifact["job"])
    client.model.verify_source(client.api, base)
    client.verify_candidate(candidate, base)
    if "patch_sha256" in artifact:
        client.load_patch(artifact["patch_sha256"])
    else:
        client.delta().verify_whole_texts(base, candidate)
        if "guard" in artifact:
            need(client.delta().whole_guard(candidate) == artifact["guard"], "GUARD_CHANGED")
        if "probe" in artifact:
            need(pre_review(client.project, client.model, candidate) == artifact["probe"],
                 "WHOLE_PREFLIGHT_CHANGED")
    return quality.check(client.project, artifact["quality"], base, candidate, artifact["job"])


def stage(client, packet, answer, *, integrate):
    project = client.project
    base, plan = packet["basis"], packet["plan"]
    scope = plan["scope"]
    need(answer.get("result") and answer.get("evidence"), "EDIT_EVIDENCE")
    job = packet["job"]
    artifact = dict(job=job, basis=base, result=answer["result"], evidence=answer["evidence"])
    if project.whole(scope):
        need(answer.get("changed") == scope and "patch" not in answer, "WHOLE_SCOPE")
        candidate = client.model.proposed(answer["candidate"], base, job)
        client.verify_candidate(candidate, base)
        delta = client.delta()
        delta.verify_whole_texts(base, candidate)
        if "geometry_v1" in project.model:
            artifact["guard"] = delta.whole_guard(candidate)
        if any(r["type"] == "material" for r in project.model["resources"].values()):
            probe = pre_review(project, client.model, candidate)
            need(not probe["error"] and not probe["migration_required"], "WHOLE_PREFLIGHT")
            artifact["probe"] = probe
    else:
        patch = answer["patch"]
        dynamic = packet.get("dynamic")
        need("candidate" not in answer, "TYPED_DELTA_REQUIRED")
        if not dynamic:
            need(all(project.model["resources"][op["resource"]]["type"] in plan["operation_types"]
                     for op in patch["operations"]), "OUTSIDE_PLANNED_OPERATION_TYPE")
        h = client.store_patch(base, scope, patch, dynamic)
        row = dict(worker_basis=base, scope=scope, patch_sha256=h, dynamic=dynamic)
        candidate = integrate(base, row, job)
        artifact["patch_sha256"] = h
    artifact["candidate"] = candidate
    artifact["quality"] = client.quality_capture(job, base, candidate)
    verify(client, artifact)
    return artifact
