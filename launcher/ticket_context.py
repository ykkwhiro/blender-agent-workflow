"""Project a verified single job for reasoning. No transport, launch, or authority."""
from copy import deepcopy
import re

from studio.api import data, need, sha
from studio.durable import ident, digest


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
        return dict(required=["result","evidence"],artifact="Return the candidate separately to the host.")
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
        # Only declared links and the frozen shortlist. No catalog, full issue or thread.
        packet["research"] = {k:contract[k] for k in
                              ("sha256","required","presented","prior_plan_sha256","instructions")}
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


def material(packet, key, read):
    """Read one explicitly bound ID through a trusted, job-scoped local resolver."""
    need(packet["status"]=="ready" and sha(data(packet["context"]))==packet["context_sha256"],
         "CONTEXT_CHANGED")
    item = next((r for r in packet["context"]["materials"] if r["id"]==key),None)
    need(item, "MATERIAL_NOT_LISTED")
    raw = read(key)
    need(type(raw) is bytes and sha(raw)==item["sha256"], "MATERIAL_CHANGED")
    return raw


def result(start, packet, answer):
    """Bind plain role output before the trusted host attests the actual terminal bytes."""
    job = start["job"]
    need((start.get("run") is True or start.get("edit_ready") is True)
         and packet["status"]=="ready" and type(answer) is dict, "NO_CONFIRMED_TURN")
    ctx = packet["context"]
    if job["role"]=="review":
        from launcher.cold_handoff import review_context
        expected,_ = review_context(job,ctx["acceptance"])
        need(expected==packet and set(answer)=={"verdict","result"} and
             answer["verdict"] in ctx["reply"]["verdict"] and _text(answer["result"]), "REVIEW_RESULT")
        return "finish",answer | {k:job[k] for k in ("base","candidate","quality_receipt_sha256")}
    target = {k:job[k] for k in ("job","issue","base","model_sha256")}
    brief = None if "reference_links" in ctx else dict(
        target=target,materials=ctx["materials"],acceptance=ctx["acceptance"])
    need(context(job,brief)==packet, "CONTEXT_CHANGED")
    need(not set(answer) & {"job","thread","grant","comparison","basis","base","expected_seq",
                            "provider_receipt","dispatch","research_dependency_attestation"},
         "HOST_FIELDS")
    if ctx["task"]=="inspection":
        need(set(answer) in ({"finding"},{"findings"}),"INSPECTION_RESULT")
        return ("report-finding" if "finding" in answer else "finish",answer)
    if job["role"]=="research":
        approved = ctx["reply"]["verdict"]
        need("decision" not in answer and answer.get("verdict") in (approved,"hold"),"RESEARCH_RESULT")
        if answer["verdict"]=="hold":
            need(set(answer)=={"verdict","reason"} and _text(answer["reason"]),"HOLD_FIELDS")
        elif "comparison" not in job:
            required=set(ctx["reply"]["required"])
            need(required<=set(answer)<=required|({"vertex_request"} if ctx["task"]=="plan" else set()),
                 "ROLE_RESULT_FIELDS")
        if "research" in ctx and answer["verdict"]==approved:
            declaration = answer.get("research_evidence",{})
            if declaration.get("complete") is True:
                # Fill only mechanical pins. The researcher still declares actual use.
                bindings = {k:ctx["research"][k] for k in
                            ("sha256","asset_sha256","prior_plan_sha256")}
                answer = answer | {"research_evidence":bindings | declaration}
            need(answer.get("research_evidence",{}).get("sha256")==ctx["research"]["sha256"],
                 "RESEARCH_DECLARATION_REQUIRED")
        return "finish",answer | ({"comparison":job["comparison"]} if "comparison" in job else {})
    if ctx["task"]=="plan":
        pins = {k:job[k] for k in ("expected_seq","basis","comparison")}
        if "verdict" in answer:
            need(set(answer)=={"verdict","reason"} and answer["verdict"] in ("hold","research"),
                 "PLANNING_RESULT")
            return "finish",answer | pins
        return "prepare-worker",answer | pins
    need(ctx["allow_edit"] and start.get("grant") and ctx["scope"], "NO_RESERVATION")
    return "finish",answer | {"base":job["base"],"grant":start["grant"]}
