"""Cold handoff to trusted local hosts. No execution, provider, or ledger writes."""
from pathlib import Path
import shutil
import tempfile

from launcher.ticket_context import material, context
from studio.api import data, digest, sha, need
from studio import quality_report


def stage(packet, model, read, parent, *, reserve_bytes):
    """Materialize only the assigned bytes. Use a host-owned empty parent per process."""
    if packet["status"] != "ready":
        return packet
    ctx = packet["context"]
    need(sha(data(ctx))==packet["context_sha256"], "CONTEXT_CHANGED")
    need(type(reserve_bytes) is int and reserve_bytes>=0, "DISK_BUDGET")
    model = Path(model)
    try:
        if not model.is_file() or digest(model)!=ctx["model_sha256"]:
            return dict(status="needs_input",fields=["model"])
        raw = data(ctx)
        files = {}
        if ctx["materials"] and not callable(read):
            return dict(status="needs_input", fields=["material_reader"])
        for ref in ctx["materials"]:
            files[ref["sha256"]] = material(packet,ref["id"],read)
    except (OSError, KeyError, ValueError):
        return dict(status="needs_input",fields=["material"])
    required = len(raw)+model.stat().st_size+sum(map(len,files.values()))+reserve_bytes
    free = shutil.disk_usage(parent).free
    if free < required:
        return dict(status="hold",reason="capacity",required=required,free=free)
    folder = Path(tempfile.mkdtemp(dir=parent,prefix="job-"))
    try:
        shutil.copyfile(model,folder/"model.blend")
        need(digest(folder/"model.blend")==ctx["model_sha256"],"MODEL_CHANGED")
        for h, content in files.items():
            (folder/h).write_bytes(content)
            need(digest(folder/h)==h, "MATERIAL_CHANGED")
        (folder/"context.json").write_bytes(raw)
        need(digest(folder/"context.json")==packet["context_sha256"],"CONTEXT_CHANGED")
    except BaseException:
        shutil.rmtree(folder)
        raise
    return dict(status="ready",folder=folder,required=required,free=free)


def inspection(project, review, review_pin, calibration_pin, acceptance):
    """Turn matching captures into a read-only inspection. This returns no vote."""
    measured = quality_report.report(project,review,review_pin,calibration_pin)
    report = measured["report"]
    if report["state"]!="inspection_required":
        return dict(status="hold",reason=report["reason"],measurement=measured)
    files = {}
    for row in review["quality_receipt"]["conditions"]:
        for label, image in row["images"].items():
            files[row["condition"]["name"]+"."+label] = image
    brief = dict(acceptance=acceptance,materials=[dict(id=k,sha256=v["sha256"]) for k,v in files.items()])
    # Bind the candidate as the inspection model, keeping the earlier basis on the host.
    job = dict(job=review["job"],issue=review["issue"],role="inspection",
               event=review["quality_receipt_sha256"],base=review["candidate"]["commit"],
               model_sha256=review["candidate"]["model_sha256"],
               perspective=review["input_data"]["problem"])
    brief["target"] = {k:job[k] for k in ("job","issue","base","model_sha256")}
    packet = context(job,brief)
    return dict(status=packet["status"],packet=packet,measurement=measured,
                paths={k:Path(v["file"]) for k,v in files.items()})
