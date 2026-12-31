"""Bind role output to the host and preserve the original context imports."""
from studio.api import data, need, sha
from studio.ticket_context import (
    _text, binding_for, context, material, reply_format, ticket_context,
)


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
            if ctx["research"].get("ticket_only") is True and declaration.get("complete") is True:
                need(declaration.get("consulted_issues")==[job["issue"]]
                     and declaration.get("title_only_issues")==[]
                     and declaration.get("cited_issues") in ([],[job["issue"]]),
                     "ASSIGNED_TICKET_ONLY")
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
    if "verdict" in answer or "editing_stopped" in answer:
        # Explicit surrender of this edit grant, never a provider stop receipt.
        need(set(answer)=={"verdict","reason","editing_stopped"} and answer["verdict"]=="hold"
             and answer["editing_stopped"] is True and _text(answer["reason"]), "EDIT_HOLD_REQUIRED")
        return "fail",dict(reason=answer["reason"],grant=start["grant"])
    return "finish",answer | {"base":job["base"],"grant":start["grant"]}
