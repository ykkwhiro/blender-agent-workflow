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

def inspect(config, roles=None, basis=None, runtime=None, monitoring=None, viewer=None, github_read=False, model_preflight=False, queue=None,
            role_evidence=None, trusted_observations=False, require_monitor=True, require_viewer=True, max_evidence_age=3600):
    r={}
    if type(max_evidence_age) is not int or not 60<=max_evidence_age<=86400:raise ValueError("EVIDENCE_AGE")
    g=None;snapshot=None
    def put(k,s,e,n): r[k]=check(s,e,n)
    try:
        p=load(config)
    except (ValueError, KeyError, TypeError,OSError):
        put("configuration","needs_config","Configuration schema or file invalid.","Correct project JSON; do not copy example identity.")
        return {"ready":False,"local_preflight":{"ready":False},"operational_readiness":{"ready":False},"checks":r}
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
            ref,board,issues=g.snapshot()
            if board.get("project")!=p.identity: raise ValueError("config")
            remote=board["basis"]
            if basis is not None and remote!=basis: raise ValueError("basis")
            b.verify_source(g.api,remote,metadata_only=True)
            pointer=remote
            snapshot=(ref,board,issues)
            put("repository","verified","Authenticated GET confirms private repository and configured owner.","Keep project configuration private.")
            put("working_basis","verified","Durable queue and branch basis match.","No mutation performed.")
        except Exception:
            snapshot=None;g=None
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
    # Command schema or explicit external actor binding, never proof of execution.
    from .doctor_evidence import role_sources,verify_roles,verify_monitor,verify_viewer,rows_for
    try:
        role_sources(p,roles)
        put("role_schema","verified","Required private role commands or external actor bindings accepted (not launched).","Verify actual actor observation and durable receipts.")
    except Exception:
        put("role_schema","needs_config","Missing or invalid trusted role command or binding.","Supply every configured role.")
    proofs=verify_roles(p,roles,role_evidence,g,snapshot,runtime,trusted=trusted_observations,max_age=max_evidence_age)
    all_roles=all(v=="verified" for v in proofs.values())
    put("provider_execution","verified" if all_roles else "unknown",
        "All configured role actors have matching authenticated durable receipts and explicitly trusted runtime observations." if all_roles else "One or more configured roles lack independently matched actor/receipt evidence.",
        "No provider was launched or billed by this diagnostic; verify authorized runtime/provider connection and current receipts.")
    if p.workflow:
        put("inspection_event_controller","verified","Inspection events and screen route defined in configured workflow contract; provider execution not proven.","Run neutral workflow rehearsal and connect provider.")
    if p.cfg.get("quality_v1"):
        try:
            from .quality import policy,check_reference,adapter_files,check as check_quality
            from .api import data,sha
            policy_cfg=policy(p)
            for condition in policy_cfg["conditions"]:check_reference(condition)
            adapter=policy_cfg.get("adapter")
            adapter_files(policy_cfg)
            put("quality_setup","verified","Configured reference hashes and renderer configuration verified locally.","Check actual render execution receipt separately.")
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
            if "quality_setup" not in r:put("quality_setup","not_connected","Local renderer/reference configuration failed verification.","Check pinned files, renderer and references.")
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
    # Operational readiness is distinct from local capability/schema checks.
    # For operational quality, verify the candidate receipt from the authenticated
    # queue, not only a caller-supplied JSON report containing valid hashes.
    now=datetime.now(UTC)
    try:
        live_rows=rows_for(snapshot[1],snapshot[2],p) if snapshot else []
    except Exception:live_rows=[];snapshot=None
    qual=False
    if snapshot and p.cfg.get("quality_v1"):
        try:
            from .quality import check as check_quality
            current_basis=snapshot[1]["basis"]
            candidates=[row for row in live_rows if row.get("role")=="review" and row.get("quality_receipt")
                        and ((row.get("state")=="reviewed" and row.get("candidate")==current_basis)
                             or (row.get("state") in ("assigned","running") and row.get("basis")==current_basis))]
            for row in sorted(candidates,key=lambda v:v["seq"],reverse=True):
                rec=row["quality_receipt"]
                try:
                    if rec["basis"]!=row.get("basis") or rec["candidate"]!=row.get("candidate"):continue
                    check_quality(p,rec,row["basis"],row["candidate"],row["job"]);qual=True;break
                except Exception:continue
        except Exception:qual=False
    put("quality_runtime","verified" if qual else "unknown" if p.cfg.get("quality_v1") else "unsupported",
        "Current authenticated review row contains a validated exact render/reference receipt." if qual else "No matching current authenticated quality receipt verified.",
        "Produce candidate-bound render evidence on the current or directly promoted basis.")
    for name,role in (("inspection","inspection"),("deduplication","screen")):
        if role in proofs and proofs[role]=="verified":
            put(name,"verified","Configured actor observation and authenticated role receipt match.","Quality of findings remains an independent evaluation.")
    if qual and proofs.get("review")=="verified":
        put("rendering_and_visual_judgment","verified","Canonical rendering receipt and review actor receipt verified; artistic quality is not certified by doctor.","Use independent reviewer and human judgment.")
    # Complete live runtime observation must agree with the current authenticated
    # running jobs; queue rows are never substituted for actor observation.
    actual_runtime=False
    if trusted_observations and snapshot and confirmed:
        try:
            durable={row["job"]:(row["role"],row["thread"]) for row in live_rows if row.get("state")=="running"}
            observed={k:(a["role"],a["thread"]) for k,a in view["records"].items() if a["state"]=="running"}
            actual_runtime=durable==observed and view.get("mode")=="normal"
        except Exception:actual_runtime=False
    put("runtime_connection","verified" if actual_runtime else "unknown",
        "Trusted complete current actor inventory agrees with authenticated running jobs." if actual_runtime else "Current authenticated actor inventory is missing, partial, stale, untrusted or inconsistent.",
        "Connect a real observer and reconcile current jobs; no fabricated heartbeat.")
    monitor_connected=trusted_observations and verify_monitor(p,monitoring,runtime,snapshot,now)
    put("monitor_connection","verified" if monitor_connected else "unknown",
        "Fresh read-only monitor report agrees with exact live queue ref, basis and actor inventory." if monitor_connected else "No fresh matching monitored state.",
        "Run the authorized monitor on the current queue.")
    viewer_connected=verify_viewer(p,viewer,snapshot,trusted=trusted_observations,now=now)
    put("human_viewer","verified" if viewer_connected else "unknown",
        "Content-bound private open observation supplied by explicitly trusted viewer source." if viewer_connected else "No content-bound trusted private viewer open evidence.",
        "Open the current private report; a generated HTML file alone does not prove access.")
    local_keys=["configuration","capabilities","model","blender","role_schema"]
    if p.component:local_keys.append("typed_preflight")
    if p.cfg.get("quality_v1"):local_keys.append("quality_setup")
    local_ready=all(r[k]["status"]=="verified" for k in local_keys)
    required=["repository","working_basis","provider_execution","runtime_connection"]
    if p.cfg.get("quality_v1"):required.extend(["quality_runtime","rendering_and_visual_judgment"])
    if p.workflow:required.extend(["inspection","deduplication"])
    if require_monitor:required.append("monitor_connection")
    if require_viewer:required.append("human_viewer")
    # Do not use a changing remote snapshot as evidence of operational readiness.
    stable=False
    if snapshot:
        try:
            last_ref,last_board=g.board()
            stable=last_ref==snapshot[0] and last_board==snapshot[1]
        except Exception:pass
    put("snapshot_stability","verified" if stable else "unknown",
        "Remote state did not change during the read-only proof." if stable else "No stable authenticated state for this verification.",
        "Repeat against a fresh snapshot.")
    required.append("snapshot_stability")
    op_ready=local_ready and all(r[k]["status"]=="verified" for k in required)
    return {"ready":op_ready,"local_preflight":{"ready":local_ready,"required":local_keys,
             "unverified":[k for k in local_keys if r[k]["status"]!="verified"]},
            "operational_readiness":{"ready":op_ready,"required":required,
             "unverified":[k for k in required if r[k]["status"]!="verified"],"role_proofs":proofs,
             "provider_launched_by_doctor":False,"trust_boundary":"Authenticated durable GitHub state plus explicitly trusted external runtime/viewer observations. This is not independent provider credential or human-presence verification."},"checks":r}

def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--config",required=True)
    for n in ("roles","basis","runtime","monitoring","viewer","queue","role_evidence"): a.add_argument("--"+n.replace("_","-"))
    a.add_argument("--github-read",action="store_true")
    a.add_argument("--preflight",action="store_true")
    a.add_argument("--trust-observations",action="store_true",help="Operator-authorized actual external runtime/private-viewer observations only; never worker self-report")
    a.add_argument("--require-monitor",action=argparse.BooleanOptionalAction,default=True)
    a.add_argument("--require-viewer",action=argparse.BooleanOptionalAction,default=True)
    a.add_argument("--max-evidence-age",type=int,default=3600)
    x=a.parse_args()
    try: print(json.dumps(inspect(x.config,*(obj(getattr(x,n)) for n in ("roles","basis","runtime","monitoring","viewer")),github_read=x.github_read,model_preflight=x.preflight,queue=obj(x.queue),role_evidence=obj(x.role_evidence),trusted_observations=x.trust_observations,require_monitor=x.require_monitor,require_viewer=x.require_viewer,max_evidence_age=x.max_evidence_age),ensure_ascii=False,indent=2))
    except (ValueError,OSError,TypeError): print(json.dumps({"ready":False,"error":"Invalid private diagnostic input; check paths and JSON."})); raise SystemExit(2)

if __name__=="__main__": main()
