"""Project a verified single job for reasoning. No transport, launch, or authority."""
from copy import deepcopy
import re

from .api import data, need, sha
from .durable import ident, digest


def _text(value):
    return type(value) is str and 0 < len(value.strip()) <= 4096


def binding_for(job):
    """Project registered inspection instructions without a second host brief."""
    if job["role"]=="inspection" and "inputs" in job:
        inputs = job["inputs"]
        return dict(acceptance=inputs["conditions"],
                    files={a["kind"]+"-"+a["sha256"]:a for a in inputs["assets"]})
    return job.get("role_inputs") or {}


def reply_format(job, ctx):
    """Only role-owned output; no provider tokens or full Issue catalog."""
    task = ctx["task"]
    if ctx.get("independent_review"):
        return dict(required=["verdict","result"],verdict=["pass","revise","hold"])
    if task=="inspection":
        return dict(required=["findings"],max_findings=job.get("max_findings"),
                    finding=["title","problem","reference","priority"],priority=job.get("priorities",[]))
    if task=="edit":
        return dict(required=["result","evidence"],artifact="Return the candidate separately to the host.",
                    hold=dict(verdict="hold",reason="Why no candidate can be submitted",editing_stopped=True))
    if job["role"]=="worker":
        return dict(required=["reference","method","scope","operation_types"],stop=["hold","research"])
    study = task=="research" and "comparison" not in job
    fields = ["verdict","reason","reference","research_evidence"]
    if not study:
        fields.extend(["method","scope","operation_types"])
        if ctx.get("acceptance_required"):
            fields.append("acceptance")
    return dict(required=fields,verdict="studied" if study else "different" if "comparison" in job else "ready",
                hold=dict(verdict="hold",reason="string"),
                reference="Sources actually read, with title and URL or identifier" if study else "Plan references",
                reason="Findings and limits" if study else "Rationale",
                research_evidence=dict(complete=True,consulted_issues="string[] including required",
                                       cited_issues="string[]",title_only_issues="string[]"))


def context(job, brief=None):
    """Only the returned context goes to a role. Use before start and on continuation."""
    role = job["role"]
    need(role in ("inspection","research","worker"), "SEPARATE_ROLE_REQUIRED")
    task = ("plan" if job.get("planning") else "edit") if role=="worker" else role
    if role=="research" and job.get("study"):
        task="plan"
    target = {k:job[k] for k in ("job","issue","base","model_sha256")}
    registered = task=="inspection" and "inputs" in job and brief is None
    binding = binding_for(job) if registered else job.get("role_inputs") or {}
    if brief is None:
        brief = dict(target=target,acceptance=binding.get("acceptance"),
                     materials=[dict(id=k,sha256=v["sha256"]) for k,v in binding.get("files",{}).items()])
    need(type(brief) is dict and brief.get("target")==target, "BRIEF_TARGET_CHANGED")
    src = job.get("input_data", {})
    problem = job.get("perspective") if task=="inspection" else src.get("problem")
    reference = (job.get("inputs",{}).get("conditions") if task=="inspection" else src.get("reference"))
    missing = []
    if not _text(problem):
        missing.append("problem")
    pending = role=="research" and not binding.get("acceptance") and not brief.get("acceptance")
    if not pending and (not _text(brief.get("acceptance")) or
            "acceptance" in binding and binding["acceptance"]!=brief.get("acceptance")):
        missing.append("acceptance")
    refs = brief.get("materials")
    if type(refs) is not list or len(refs)>64 or not all(
        type(r) is dict and set(r)=={"id","sha256"} and ident(r["id"]) and digest(r["sha256"])
        for r in refs
    ) or len({r["id"] for r in refs}) != len(refs):
        missing.append("materials")
    elif not _text(reference) and not refs:
        missing.append("reference")
    elif task=="inspection" and not {a["sha256"] for a in job.get("inputs",{}).get("assets",[])} <= {
        r["sha256"] for r in refs
    }:
        missing.append("inspection_assets")
    contract = job.get("research_contract") if role=="research" else None
    bound = job.get("role_inputs")
    if role in ("research","worker"):
        if not isinstance(bound,dict) or sha(data(bound))!=job.get("role_inputs_sha256"):
            missing.append("role_inputs")
        elif "hold" in bound:
            missing.append(bound["hold"])
        elif bound.get("issue")!=job["issue"] or bound.get("source")!=src.get("source"):
            missing.append("subject")
        elif "materials" not in missing and "files" in bound:
            if {k:v["sha256"] for k,v in bound["files"].items()}!={x["id"]:x["sha256"] for x in refs}:
                missing.append("required_materials")
        if contract and (not bound or bound.get("proof_sha256")!=contract.get("sha256")
                         or set(bound.get("subjects",{}))!=set(contract.get("required",[]))):
            missing.append("required_sources")
        if isinstance(bound,dict) and bound.get("ticket_only") is True:
            subject = bound.get("subjects",{})
            if set(subject)!={job["issue"]} or set(subject[job["issue"]])!={"source","materials"}:
                missing.append("assigned_ticket_only")
            if contract and (contract.get("ticket_only") is not True
                             or contract.get("required")!=[job["issue"]]
                             or contract.get("presented")!=[] or contract.get("available_issues")!=[job["issue"]]
                             or job.get("compare_issues",{})):
                missing.append("assigned_ticket_only")
    if contract and "materials" not in missing:
        needed = {a["sha256"] for a in contract["assets"]}
        if not needed <= {r["sha256"] for r in refs}:
            missing.append("research_assets")
        if contract.get("prior_plan_sha256"):
            prior = job.get("prior_plan")
            if (type(prior) is not dict or set(prior) not in ({"method","reference"},
                    {"method","reference","acceptance"}) or not all(map(_text,prior.values()))
                    or sha(data(prior))!=contract["prior_plan_sha256"]):
                missing.append("prior_plan")
    if reference and not _text(reference):
        missing.append("reference")
    plan = job.get("plan") or {}
    method = plan.get("method") or src.get("proposal")
    if isinstance(method,str):
        method = re.sub(r"<!-- workflow-finding:[a-f0-9]{64} -->", "", method).strip()
    if task=="edit" and not _text(method):
        missing.append("method")
    if method and not _text(method):
        missing.append("method_format")
    if missing:
        return dict(status="needs_input", target=target, fields=missing)
    # Available planning choices are distinct from the reserved editing scope.
    editing = task=="edit"
    allowed = job.get("scope",[]) if editing else job.get("allowed_scopes",[])
    operations = job.get("requested_types",[]) if editing else job.get("supported_operation_types",[])
    packet = dict(version="ticket-context.v1",task=task,**target,problem=problem,
                  reference=reference,materials=refs,acceptance=brief.get("acceptance"),
                  scope=allowed,operation_types=operations,
                  allow_edit=editing and job.get("allow_edit") is True)
    if job.get("hold_reason"):
        packet["hold_reason"]=job["hold_reason"]
    if role=="research" and task=="plan":
        packet["study"]=job["study"]
    if task=="research" and "comparison" not in job:
        packet.update(scope=[],operation_types=[])
        method=None
    elif pending:
        packet["acceptance_required"] = "Specify target, measurement and pass criterion or return hold."
    if role in ("research","worker"):
        for key in ("supplement","cautions","correction"):
            if key in bound:
                packet[key] = bound[key]
        if "subjects" in bound:
            packet["sources"] = bound["subjects"]
            packet["proof_sha256"] = bound["proof_sha256"]
    if contract:
        # Native ticket roles receive only their own subject; legacy roles keep their contract. No catalog, full issue or thread.
        packet["research"] = {k:contract[k] for k in
                              ("sha256","required","presented","prior_plan_sha256","instructions")}
        if contract.get("ticket_only") is True:
            packet["research"]["ticket_only"] = True
        packet["research"]["asset_sha256"] = [a["sha256"] for a in contract["assets"]]
        packet["research"]["titles"] = {k:job["compare_issues"][k] for k in contract["presented"]}
        if contract.get("prior_plan_sha256"):
            packet["research"]["prior_plan"] = prior
    if method:
        packet["method"] = method
    if task=="inspection":
        packet["event"] = job["event"]
        if registered:
            # Keep the logical names for findings; only digest-named files are staged.
            packet["reference"] = None
            packet["reference_links"] = {key:a["path"] for key,a in binding["files"].items()}
        if job.get("independent_review") is True:
            packet["independent_review"] = True
    if _text(plan.get("reference")):
        packet["plan_reference"] = plan["reference"]
    packet["reply"]=reply_format(job,packet)
    return dict(status="ready", context=deepcopy(packet), context_sha256=sha(data(packet)))


def ticket_context(job):
    """Native workers consume one declared ticket. Never trim a proof to fit."""
    from . import inspection_inputs, research_evidence

    target = {k:job[k] for k in ("job","issue","base","model_sha256") if k in job}
    try:
        role = job["role"]
        need(role in ("inspection","research","worker"), "ticket_role")
        if role=="inspection":
            inputs, fingerprint = inspection_inputs.manifest(job["inputs"])
            need(inputs==job["inputs"] and fingerprint==job["inputs_sha256"], "inspection_inputs")
        packet = context(job)
        if packet["status"]!="ready" or role=="inspection":
            return packet
        ctx = packet["context"]
        bound = job["role_inputs"]
        sources = bound.get("subjects",{})
        issue = job["issue"]
        need(issue in sources and sources[issue]["source"]==bound["source"]
             and digest(bound.get("proof_sha256")), "required_sources")
        names = set()
        for key, source in sources.items():
            fields = {"source","materials"}
            if key!=issue:
                fields.update(("title","problem","reference","supplement","cautions","correction"))
            need(set(source)<=fields and digest(source["source"]) and type(source["materials"]) is list,
                 "required_sources")
            names.update(source["materials"])
        need(names==set(bound["files"]), "required_materials")
        if role=="research":
            contract = job.get("research_contract") or {}
            need("comparison" not in job and contract.get("mode")==research_evidence.MODE,
                 "ticket_research")
            linked = set(sources)-{issue}
            need(research_evidence.ids(contract["presented"])==linked
                 and all(job["compare_issues"][k]==sources[k]["title"] for k in linked),
                 "required_sources")
            need(sorted(bound["files"].values(),key=lambda a:a["path"])==contract["assets"],
                 "required_materials")
            # Queue advertises a separate study through its finish fields. Combined
            # legacy research must not silently turn into either of the two steps.
            need(set(job["finish_fields"])==set(ctx["reply"]["required"])-{"acceptance"},
                 "research_stage")
            if "study" in job:
                study = job["study"]
                need(set(study)=={"reference","findings"} and all(_text(v) for v in study.values()),
                     "study")
        else:
            plan = job.get("plan") or {}
            need(ctx["task"]=="edit" and _text(plan.get("method")) and _text(plan.get("reference")),
                 "plan")
        if ctx["task"] in ("plan","edit"):
            need(ctx["scope"] and ctx["operation_types"], "scope")
        return packet
    except ValueError as exc:
        fields = [str(exc)]
    except (KeyError, TypeError, AttributeError):
        fields = ["ticket_inputs"]
    return dict(status="needs_input",target=target,fields=fields)


def material(packet, key, read):
    """Read one explicitly bound ID through a trusted, job-scoped local resolver."""
    need(packet["status"]=="ready" and sha(data(packet["context"]))==packet["context_sha256"],
         "CONTEXT_CHANGED")
    item = next((r for r in packet["context"]["materials"] if r["id"]==key),None)
    need(item, "MATERIAL_NOT_LISTED")
    raw = read(key)
    need(type(raw) is bytes and sha(raw)==item["sha256"], "MATERIAL_CHANGED")
    return raw
