"""Read-only project installation diagnostics; no launch, paid API or repository writes."""
import argparse
import json
import shutil
import subprocess
from pathlib import Path
from datetime import datetime, UTC
from .project import load
from .basis import ModelBasis
from .capabilities import describe

STATUSES = {"verified", "needs_config", "not_connected", "unsupported", "unknown"}

def check(status, evidence, next_action):
    assert status in STATUSES
    return {"status": status, "evidence": evidence, "next": next_action}

def obj(path):
    return json.loads(Path(path).read_text()) if path else None

def fresh(timestamp, seconds=120):
    try:
        age=(datetime.now(UTC)-datetime.fromisoformat(timestamp)).total_seconds()
        return 0 <= age <= seconds
    except (ValueError, TypeError): return False

def inspect(config, roles=None, basis=None, runtime=None, monitoring=None, viewer=None, github_read=False, model_preflight=False, queue=None):
    r={}
    def put(k,s,e,n): r[k]=check(s,e,n)
    try:
        p=load(config)
    except (ValueError, KeyError, TypeError,OSError):
        put("configuration","needs_config","Configuration schema or file invalid.","Correct project JSON; do not copy example identity.")
        return {"ready":False,"checks":r}
    put("configuration","verified","Project configuration schema accepted.","Use a separate private environment for each project.")
    cap=describe(p)
    put("capabilities","verified","Capability contract generated (not evidence of live integration).","Use these checks rather than capability declaration for readiness.")
    b=ModelBasis(p)
    pointer=basis or p.model["seed"]
    if basis is None:
        put("working_basis","unknown","Only configured seed selected; current queue not checked.","Supply a verified current queue basis or enable GitHub GET.")
    else:
        put("working_basis","unknown","Supplied basis has not been verified against remote queue.","Use --github-read to compare with durable state.")
    if not shutil.which("gh"):
        put("repository","not_connected","GitHub CLI not found.","Install and authenticate GitHub CLI for the private project.")
    elif not github_read:
        put("repository","unknown","GitHub CLI found; remote identity/privacy/auth not tested.","Run --github-read for authorized GET-only verification.")
    else:
        try:
            from .issue_store import GitHub
            g=GitHub(False,p)
            repo=g.api("")
            user=g.api("user")
            if repo.get("private") is not True or repo.get("full_name","").casefold()!=p.repository.casefold() or user.get("login","").casefold()!=p.owner.casefold():
                raise ValueError("repository")
            _,board=g.board()
            if board.get("project")!=p.identity: raise ValueError("config")
            remote=board["basis"]
            if basis is not None and remote!=basis: raise ValueError("basis")
            b.verify_source(g.api,remote,metadata_only=True)
            pointer=remote
            put("repository","verified","Authenticated GET confirms private repository and configured owner.","Keep project configuration private.")
            put("working_basis","verified","Durable queue and branch basis match.","No mutation performed.")
        except Exception:
            put("repository","not_connected","Authorized GET privacy, identity, state, or branch verification failed.","Check credentials, private project identity and basis; never expose credentials.")
    try:
        b.verify_file(pointer)
        put("model","verified","Local immutable model header and SHA-256 match selected pointer.","Use the checked pointer.")
    except Exception:
        put("model","needs_config","Selected immutable local model failed verification.","Restore matching verified model file.")
    exe=shutil.which("blender")
    if not exe:
        put("blender","not_connected","Executable not found.","Install supported Blender.")
    else:
        try:
            out=subprocess.run([exe,"--version"],capture_output=True,text=True,timeout=15)
            line=next((x for x in out.stdout.splitlines() if x.startswith("Blender ")),"")
            if out.returncode or not line: raise ValueError("version")
            put("blender","verified","Blender version command succeeded: "+line[:60],"Check version compatibility in installation guide.")
        except Exception:
            put("blender","unknown","Blender could not be checked.","Run Blender --version locally.")
    if not p.component:
        put("typed_preflight","unsupported","Whole-model mode does not implement typed edits.","Choose typed_exclusive_v1 to enable component merge.")
    elif not model_preflight:
        put("typed_preflight","unknown","Typed preflight not executed.","Run --preflight on selected immutable model.")
    elif r["model"]["status"]!="verified":
        put("typed_preflight","needs_config","Model verification failed.","Fix the immutable model first.")
    else:
        try:
            from adapters.blender_delta import Delta
            Delta(p,b).preflight(pointer)
            put("typed_preflight","verified","Actual Blender typed preflight succeeded.","Recheck when model configuration changes.")
        except Exception:
            put("typed_preflight","not_connected","Actual Blender typed preflight failed.","Run the private preflight CLI for detailed diagnostics.")
    # Command existence is deliberately distinct from provider auth/inference.
    if not isinstance(roles,dict):
        put("role_schema","needs_config","No trusted role commands supplied.","Supply private role command JSON.")
    else:
        needed=set(p.roles)
        good=needed==roles.keys() and all(isinstance(roles[k],list) and roles[k] and all(isinstance(x,str) and x for x in roles[k]) and shutil.which(roles[k][0]) for k in needed)
        put("role_schema","verified" if good else "needs_config","Required role command executables checked; not launched." if good else "Missing or invalid required command.","Configure every supported role; verify on a neutral fixture separately.")
    put("provider_execution","unknown","No real provider was started or billed by this diagnostic.","Use an authorized neutral adapter rehearsal with real actor observation; test provider credentials separately.")
    if p.workflow:
        put("inspection_event_controller","verified","Inspection events and screen route defined in configured workflow contract; provider execution not proven.","Run neutral workflow rehearsal and connect provider.")
        try:
            from .quality import policy,check_reference,adapter_files,check as check_quality
            from .api import data,sha
            policy_cfg=policy(p)
            for condition in policy_cfg["conditions"]:check_reference(condition)
            adapter=policy_cfg.get("adapter")
            adapter_files(policy_cfg)
            put("quality_render_adapter","unknown" if adapter else "verified","Trusted static argv configured; real execution receipt is required." if adapter else "Built-in named scene renderer configured; real candidate receipt is required.","Check actual candidate receipt after rendering.")
            evidence=(queue or {}).get("quality_evidence")
            if evidence and queue.get("project")==p.identity and queue.get("repo")==p.repository:
                receipt=evidence["receipt"]
                got=check_quality(p,receipt,receipt["basis"],receipt["candidate"],receipt["job"])
                if got!=evidence["receipt_sha256"]:raise ValueError("hash")
                put("quality_gate","verified","Trusted candidate/previous/reference images and exact receipt hashes checked.","Verify actual independent visual verdict.")
                put("quality_render_adapter","verified","Exact receipt confirms configured renderer succeeded.","Compare actual images independently.")
            else:put("quality_gate","unknown","Quality policy references verified; no matched candidate receipt supplied.","Supply current queue snapshot after real review claim.")
        except Exception:
            put("quality_gate","not_connected","Required reference or quality receipt verification failed.","Check project reference and real render receipt.")
            put("quality_render_adapter","not_connected","Renderer executable, pinned files, or exact receipt could not be verified.","Configure and verify the trusted renderer.")
    for name in ("inspection","deduplication","rendering_and_visual_judgment"):
        c=cap["capabilities"].get(name,{})
        put(name,"not_connected" if c.get("status") in ("available","requires_adapter") else "unsupported",
            "Capability declaration is not a verified active integration.","Connect and verify through an actual neutral fixture workflow.")
    from studio.monitor import runtime_view, thresholds
    view=runtime_view(p,runtime,datetime.now(UTC),thresholds({}))
    confirmed=view.get("quality")=="confirmed"
    put("runtime_observation","verified" if confirmed else "unknown",
        "Current complete project runtime observation accepted by monitor schema." if confirmed else "Complete current project observation not established.",
        "Connect the actual runtime inventory; never substitute queue state for actor count.")
    put("monitor","unknown","No live monitor poll verified.","Run monitor_service and verify fresh matching project snapshot and findings.")
    if isinstance(monitoring,dict) and monitoring.get("read_only") is True and fresh(monitoring.get("at")) and (monitoring.get("metrics") or {}).get("project")==p.identity and (monitoring.get("metrics") or {}).get("snapshot_status")=="verified":
        put("monitor","verified","Fresh, matching project monitor report with verified queue snapshot.","Verify service continuity separately; this verifies one observed cycle.")
    put("human_viewer","not_connected","No running human UI verified.","Generate private static viewer report; verify local access and project-specific evidence.")
    if isinstance(viewer,dict) and viewer.get("project")==p.identity and fresh(viewer.get("generated_at")) and viewer.get("read_only") is True:
        put("human_viewer","unknown","Fresh private viewer snapshot reported, human access not verified.","Open private report locally; no comment submission until authorized intake connected.")
    return {"ready":all(x["status"]=="verified" for x in r.values()),"checks":r}

def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--config",required=True)
    for n in ("roles","basis","runtime","monitoring","viewer","queue"): a.add_argument("--"+n)
    a.add_argument("--github-read",action="store_true")
    a.add_argument("--preflight",action="store_true")
    x=a.parse_args()
    try: print(json.dumps(inspect(x.config,*(obj(getattr(x,n)) for n in ("roles","basis","runtime","monitoring","viewer")),github_read=x.github_read,model_preflight=x.preflight,queue=obj(x.queue)),ensure_ascii=False,indent=2))
    except (ValueError,OSError,TypeError): print(json.dumps({"ready":False,"error":"Invalid private diagnostic input; check paths and JSON."})); raise SystemExit(2)

if __name__=="__main__": main()
