"""Cold handoff to trusted local hosts. No execution, provider, or ledger writes."""
from pathlib import Path
import shutil
import tempfile

from launcher.ticket_context import material, context
from studio.api import data, digest, sha, need
from studio import quality_report, ticket_links


# The transport sends prompt.txt unchanged with this folder as its input root.
# Keep variable content in the verified context, never in the instructions.
_ROLE = {
    "inspection": "検査。初回は findings に所見（title, problem, reference, priority）を返し、参照名には reference_links を使う。independent_review が真なら基準と候補を独立に目視比較し、数値だけで合格にせず verdict（pass/revise/hold）と result を返す。",
    "research": "調査。対象に関連する論文・記事・フォーラム・コラム等を許可された範囲で探し、確認した出典と知見・限界を報告する。試作・方針決定・編集はしない。根拠不足なら hold。",
    "plan": "方針。問題と調査結果から実装方法、根拠、必要範囲と操作種別を決め、未定の受入条件を具体化する。試作・編集はしない。",
    "edit": "実装。allow_edit が真の場合だけ scope と operation_types の範囲で方針を実装し、成果物と検証結果を返す。採否は決めない。",
}


def stage(packet, model, read, parent, *, reserve_bytes):
    """Materialize only the assigned bytes. Use a host-owned empty parent per process."""
    if packet["status"] != "ready":
        return packet
    ctx = packet["context"]
    need(sha(data(ctx))==packet["context_sha256"], "CONTEXT_CHANGED")
    need(type(reserve_bytes) is int and reserve_bytes>=0, "DISK_BUDGET")
    if ctx["task"]=="edit" and (ctx.get("allow_edit") is not True or not ctx.get("scope")):
        return dict(status="needs_input",fields=["reservation"])
    prompt = (_ROLE[ctx["task"]] + "\n"
              "正規入力は同梱の context.json。作業資料は model.blend と materials の sha256 名のファイル。"
              "実装以外は読取専用。reply に従いJSONで返す。不足は推測せず対象票に必要事項を返す。\n").encode("utf-8")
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
    required = len(prompt)+len(raw)+model.stat().st_size+sum(map(len,files.values()))+reserve_bytes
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
        (folder/"prompt.txt").write_bytes(prompt)
        need((folder/"prompt.txt").read_bytes()==prompt,"PROMPT_CHANGED")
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
    packet, files = review_context(review,acceptance)
    return dict(status=packet["status"],packet=packet,measurement=measured,
                paths={k:Path(v["file"]) for k,v in files.items()})


def review_context(review, acceptance):
    """Same projection at delivery and at result intake, with host-only pins."""
    need(review["allow_edit"] is False and sha(data(review["quality_receipt"]))==review["quality_receipt_sha256"],
         "RECEIPT_BINDING")
    criterion = ticket_links.acceptance(review["input_data"],review.get("plan"))
    if criterion:
        acceptance = criterion
    files = {}
    for row in review["quality_receipt"]["conditions"]:
        for label, image in row["images"].items():
            files[row["condition"]["name"]+"."+label] = image
    brief = dict(acceptance=acceptance,materials=[dict(id=k,sha256=v["sha256"]) for k,v in files.items()])
    # Bind the candidate as the inspection model, keeping the earlier basis on the host.
    job = dict(job=review["job"],issue=review["issue"],role="inspection",independent_review=True,
               event=review["quality_receipt_sha256"],base=review["candidate"]["commit"],
               model_sha256=review["candidate"]["model_sha256"],
               perspective=review["input_data"]["problem"])
    brief["target"] = {k:job[k] for k in ("job","issue","base","model_sha256")}
    return context(job,brief), files
