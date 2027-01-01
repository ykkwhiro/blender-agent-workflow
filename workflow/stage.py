"""Isolated input for the current Work. No execution, provider, or ledger writes."""
from pathlib import Path
import shutil
import tempfile

from studio.api import data, digest, sha, need

def material(packet, key, read):
    """Read one explicitly bound ID through a trusted, job-scoped local resolver."""
    need(packet["status"]=="ready" and sha(data(packet["context"]))==packet["context_sha256"],
         "CONTEXT_CHANGED")
    item = next((r for r in packet["context"]["materials"] if r["id"]==key),None)
    need(item, "MATERIAL_NOT_LISTED")
    raw = read(key)
    need(type(raw) is bytes and sha(raw)==item["sha256"], "MATERIAL_CHANGED")
    return raw

def stage(packet, model, read, parent, *, reserve_bytes):
    """Materialize only the assigned bytes. Use a host-owned empty parent per process."""
    if packet["status"] != "ready":
        return packet
    ctx = packet["context"]
    need(sha(data(ctx))==packet["context_sha256"], "CONTEXT_CHANGED")
    need(type(reserve_bytes) is int and reserve_bytes>=0, "DISK_BUDGET")
    if ctx["task"]=="edit" and (ctx.get("allow_edit") is not True or not ctx.get("scope")):
        return dict(status="needs_input",fields=["scope"])
    prompt = (ctx["reply"] + "\nUse context.json and model.blend. Material bytes are named by SHA256.").encode()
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
