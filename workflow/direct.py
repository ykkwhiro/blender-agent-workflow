"""One already-running registered Work. No provider, transport or second job store."""
import json
from pathlib import Path
import sys

from .stage import stage
from . import ticket_links
from studio.api import data, digest, need, sha, unique


def prompt(role):
    folder = Path(__file__).parent.parent/"roles"
    return (folder/"common.md").read_text() + (folder/(role+".md")).read_text()


def handoff(client, packet, args):
    # Keep host paths and the full render receipt on the writer.
    ctx = dict(packet)
    ctx.pop("model", None)  # Routing belongs to the launcher, not the task.
    proof = ctx.pop("artifact", None)
    model = proof["candidate"] if proof else packet["basis"]
    material = ctx.pop("materials")
    files = {link: (ticket_links.file(client, ticket_links.local_path(link)), h)
             for link, h in material["files"].items()}
    if proof:
        for row in proof["quality"]["conditions"]:
            c = row["condition"]
            for label, image in dict(row["images"], reference=dict(
                    file=c["reference"], sha256=c["reference_sha256"])).items():
                name = c["name"] + "." + label
                need(name not in files, "MATERIAL_NAME_CONFLICT")
                files[name] = (Path(image["file"]), image["sha256"])
    plan = packet.get("plan", {})
    ctx.update(task="inspection" if proof else packet["role"], independent_review=bool(proof),
               reply=ctx.pop("prompt"), allow_edit=packet["role"] == "edit",
               scope=plan.get("scope", []), operation_types=plan.get("operation_types", []),
               acceptance=plan.get("acceptance") or material["acceptance"],
               model_sha256=model["model_sha256"], reference_links=list(material["files"]),
               materials=[dict(id=k, sha256=h) for k, (_, h) in files.items()])
    if ctx["allow_edit"]:
        ctx["reply"] += " Every final edit response must include editing_stopped: true after editing has stopped."
    digest = sha(data(ctx))
    result = stage(dict(status="ready", context=ctx, context_sha256=digest),
                   client.model.path(model), lambda k: files[k][0].read_bytes(),
                   args.workspace, reserve_bytes=args.reserve_bytes)
    need(result["status"] == "ready", "HANDOFF_" + result.get("reason", "INPUT").upper())
    return dict(context_sha256=digest, input_sha256=sha(data(packet)), folder=result["folder"].name)


def receive(args, key, sent, *, resume):
    """Read one terminal reply. Resume never creates a second handoff."""
    n, job = key.split(":")
    folder = Path(args.workspace)/sent["folder"]
    need(folder.parent == Path(args.workspace) and folder.name.startswith("job-"), "DIRECT_FOLDER")
    ticket = dict(status="awaiting_result" if resume else "ticket", operation=key, job=job,
                  stage=args.stage, issue=n, context_sha256=sent["context_sha256"], folder=str(folder))
    print(data(ticket).decode(), flush=True)
    line = sys.stdin.readline()
    if not line:
        return None
    reply = json.loads(line, object_pairs_hook=unique)
    need(type(reply) is dict and set(reply) == {"job", "context_sha256", "answer"}
         and reply["job"] == job and reply["context_sha256"] == sent["context_sha256"]
         and type(reply["answer"]) is dict, "DIRECT_BINDING")
    answer = reply["answer"]
    if answer.get("verdict") not in ("hold", "revise"):
        context = folder/"context.json"
        need(context.is_file() and digest(context) == sent["context_sha256"], "CONTEXT_CHANGED")
    if args.stage == "edit":
        need(answer.get("editing_stopped") is True, "EDIT_STOP_REQUIRED")
        if answer.get("verdict") not in ("hold", "revise"):
            del answer["editing_stopped"]
    return answer
