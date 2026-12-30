"""Machine-readable installation contract; no network or live mutation."""
from .scheduler import max_effective


def describe(project):
    out = {
        "contract_version": 1,
        "component": "blender-production-dispatch",
        "project": project.project,
        "configuration": {"repository": project.repository, "state_ref": project.state_ref,
                          "role_capacity": project.capacity, "ready_backlog": project.ready_backlog,
                          "scopes": project.scopes, "configured_max": project.total_limit,
                          "effective_max": max_effective(project),
                          "model_update_strategy": "whole_blend", "model_lane": ["worker", "review"]},
        "capabilities": {
            "ticket_intake": {"status": "available", "entry": "queue", "requires": ["project issue schema"]},
            "deduplication": {"status": "available", "entry": "research finish", "requires": ["comparison snapshot", "research rationale"]},
            "role_allocation": {"status": "available", "entry": "tick", "requires": ["trusted launcher", "configured role capacity"]},
            "research_control": {"status": "available", "entry": "python -m studio.control", "requires": ["authenticated connector", "complete pinned first-parent history for lifecycle", "CAS publication", "verified issue receipt"]},
            "edit_reservation": {"status": "available", "entry": "start / check / extend", "requires": ["scope groups", "local private model"]},
            "worker_submission": {"status": "available", "entry": "worker finish", "requires": ["current basis hash", "candidate hash", "evidence"]},
            "independent_preacceptance_review": {"status": "available", "entry": "review finish", "requires": ["distinct reviewer", "candidate hash", "verdict"]},
            "whole_blend_promotion": {"status": "available", "entry": "review pass", "requires": ["local private model", "independent pass"]},
            "component_delta_merge": {"status": "requires_adapter", "reason": "Whole-blend storage adapter cannot merge independently edited components. No multi-editor claims until a compatible adapter and acceptance tests exist."},
            "parallel_model_edit": {"status": "unsupported", "reason": "Requires component_delta_merge adapter and integration/rebase proof."},
            "rendering_and_visual_judgment": {"status": "requires_adapter", "reason": "Verified local rendering is available via studio.delta_cli render. Reference views, actual inspection and independent visual judgment are project adapters."},
            "human_review_ui": {"status": "requires_adapter", "reason": "Consume queue/evidence output in the project's viewer; dispatcher does not host a viewer."}
        },
        "installation": {"configuration_required": ["project", "owner", "repository", "state_ref", "record_marker", "record_label", "ticket_prefix", "work_prefix", "condition_pattern", "priorities", "capacity", "total_limit", "ready_backlog", "worker_ids", "scopes", "model"],
                         "verify": ["python tests/dispatch_test.py", "python tests/dispatch_parallel.py", "python tests/dispatch_parallel_drill.py", "python tests/dispatch_capabilities.py", "python tests/dispatch_drill.py"],
                         "state": "Read queue and confirm no active jobs before migration; capabilities is a contract, not proof of deployment."}
    }

    if project.component:
        out["contract_version"]=2
        out["configuration"].update(model_update_strategy="typed_blender_v1",
                                    model_lane=["parallel_disjoint_workers","single_integration_reviewer"])
        out["capabilities"]["component_delta_merge"]={"status":"available","entry":"worker finish / review claim","requires":["typed proposal","verified base","resource reservation","local immutable model storage","project preflight"]}
        out["capabilities"]["parallel_model_edit"]={"status":"available","requires":["typed_blender_v1 adapter","nonoverlapping reservations","passing preflight"],"limits":"Existing mesh vertex / relative shape key / float color / stable-ID hair point / independent object location only; arbitrary .blend and topology edits rejected."}
        out["capabilities"]["whole_blend_promotion"]={"status":"disabled","reason":"Component mode exclusively promotes latest merged candidate."}
        out["capabilities"]["worker_submission"]={"status":"available","entry":"worker finish","requires":["typed patch","base hash","grant","evidence"]}
        out["installation"]["verify"].append("python tests/dispatch_delta.py")
        out["installation"]["preflight"]="python -m studio.delta_cli preflight --config PROJECT.json < basis.json"
        out["installation"]["state"]="Use separate project state_ref and board; v3 whole-blend history is not migrated implicitly."
        if "geometry_v1" in project.model:
            policy = project.model["geometry_v1"]
            out["capabilities"]["position_delta"] = dict(
                status="available", entry="studio.delta_cli proposal", type="mesh_vertex",
                scope=policy["regions"], topology=policy["topology"],
                limit="fixed ordered indices, relative offsets locked, no independent shape editing",
                locks="entire region and shared dependency groups", post_save_audit=True)
        block_types={s["type"] for s in project.model["resources"].values()}.intersection({"material","image","hair_curves","object"})
        if block_types:
            out["capabilities"]["data_block_exchange"]=dict(status="available",entry="studio.delta_cli extract / preview; worker finish / review claim",
                types=sorted(block_types),scope=sorted(k for k,keys in project.scopes.items() if any(project.model["resources"][x]["type"] in block_types for x in keys)),
                locks="existing material/image ID, transitive immutable shader group and image dependencies, shared UV mesh groups",
                limits="Existing local material, single packed FILE image, unattached/anchor-preserving Curves, or independent EMPTY/simple MESH object. Shared dependencies immutable; unknown attachments, new linked assets, animated/rigged objects and mixed block/point patches require whole fallback.",
                post_save_audit=True)
            out["capabilities"]["parallel_model_edit"]["limits"] += " Native material/image/hair Curves blocks additionally available when configured; shared dependencies/UV are mutually exclusive."
        legacy={k:s for k,s in project.model["resources"].items() if s["type"]=="legacy_curve_point"}
        if legacy:
            out["capabilities"]["legacy_curve_point"]=dict(
                status="available",entry="studio.delta_cli extract / proposal / preview; worker finish / review claim",
                type="legacy_curve_point",
                scopes=sorted(k for k,keys in project.scopes.items() if set(keys).intersection(legacy)),
                resources={k:dict(data=s["data"],users=s["users"],indices=s["indices"],max_change=s["max_change"],
                                  max_radius_change=s["max_radius_change"]) for k,s in sorted(legacy.items())},
                locks="whole existing Curve data and its single Object transform; actual optional shared material/image/node-group and evaluated Mesh geometry/transform read markers conflict with writers but not other readers",
                limits="Non-cyclic 3D NURBS/POLY, existing point xyz and radius only. First-two anchor opt-in protects both; same Curve subscopes serialize and cannot edit another anchor. Topology/settings/weight/tilt/materials/shape keys fixed. Actual Blender float values checked after write/reload. Mesh modifier/driver/evaluated-surface changes reject stale rebase.",
                fallback="Unregistered selector requires research/registration; explicit whole_blend only for genuinely global separately authorized change",
                post_save_audit=True)
            out["capabilities"]["parallel_model_edit"]["limits"] += " Existing legacy Curve xyz/radius edits are available when configured; independent Curve data may use disjoint reservations."
            out["installation"]["verify"] += ["python tests/legacy_curve_points_test.py","python tests/legacy_anchor_test.py"]
        if project.model.get("dynamic_v1"):
            out["capabilities"]["dynamic_vertices"]={"status":"available","entry":"research finish vertex_request / studio.delta_cli dynamic-prepare / proposal / preview","types":["mesh_vertex","shape_key"]+(["color"] if project.model["dynamic_v1"].get("allow_color") else []),"locks":"edited IDs plus finite adjacency halo; all relative key closures share mesh-point locks","fallback":"hold or explicit exclusive whole_blend when whole work is genuinely necessary; unknown selector requires registration",
                "local_color_locks":bool(project.model["dynamic_v1"].get("local_color_locks")),
                "color_local_contract":"Exact physical vertex/loop footprint, face dependency halo, shared material/image/UV read guards; static whole-color conflicts on that mesh. Use existing dynamic-prepare/worker reservation/extend."}
            if project.model["dynamic_v1"].get("local_color_locks"):
                out["installation"]["verify"] += ["python tests/local_color_dispatch_test.py","python tests/local_color_migration_test.py"]
    if project.hybrid:
        out["configuration"].update(model_update_strategy="typed_exclusive_v1",
                                    model_lane=["parallel_disjoint_workers","single_integration_reviewer","exclusive_whole"])
        out["capabilities"]["whole_blend_promotion"] = dict(status="available",
            scope=["whole_blend"], operation_types=["whole_blend"],
            requires=["exclusive reservation until independent review","base and candidate hash","pass"])
        out["capabilities"]["worker_submission"]["exclusive_fields"]=["grant","base","changed","candidate","result","evidence"]
        supported=bool(project.workflow and project.cfg.get("quality_v1") and
                       not any(k in project.model for k in ("geometry_v1","dynamic_v1")) and
                       any(s["type"]=="material" for s in project.model["resources"].values()))
        out["capabilities"]["whole_dependency_migration"]={
            "status":"available" if supported else "unsupported",
            "entry":"python -m studio.whole_dependency_migration",
            "requires":["exclusive whole worker grant and independent running review",
                        "verified quality receipt, strict additive dependency and lock proof",
                        "drained other roles, explicit operator-approved pinned plan"],
            "limits":"Existing native material selectors only. Existing geometry/UV/attributes and IDs protected; only output-reachable declared packed image/shader group dependency additions, named shader attributes and used new UV layers. Geometry/dynamic policy projects unsupported. No ordinary review promotion of incompatible material selectors.",
            "atomic_basis_and_config":True}

    if project.workflow:
        out["capabilities"]["direct_worker_planning"]={"status":"available" if project.cfg.get("direct_worker_v1") else "optional",
            "enabled":bool(project.cfg.get("direct_worker_v1")),
            "entry":"screen finish -> worker start (allow_edit=false) -> prepare-worker -> worker finish / review",
            "requires":["native trusted worker adapter with read-only planning turn","same job/actor","screen and current basis","verified CAS grant"],
            "fallback":"specialist research only when planner explicitly requests it; no implicit whole or unsupported scope",
            "limits":"Current one-shot durable worker endpoint cannot change sandbox or resume an edit turn under same job; incompatible with direct_worker_v1 until a tested continuation adapter is connected."}
        out["installation"]["verify"] += ["python tests/direct_worker_test.py","python tests/direct_worker_host_test.py","python tests/direct_worker_proof_test.py"]
        out["capabilities"]["inspection"]={"status":"available","entry":"tick / inspection start/finish","perspectives":project.workflow["perspectives"],"requires":["trusted configured inspection role command","model basis events"]}
        out["capabilities"]["ticket_intake"]={"status":"available","entry":"inspection finish → durable Issue outbox","basis_events":True}
        out["capabilities"]["canonical_research_retry"]={"status":"available","entry":"retry → screened → fresh research claim","requires":["owner-authenticated canonical screen finish/start/assigned history","unchanged screening subject or proved plan-only replacement","fresh research basis/comparison/attestation"],"duplicate_resurrection":False,"old_unverifiable_history":"normal screen; no reuse"}
        out["capabilities"]["deduplication"]={"status":"available","entry":"screen finish","requires":["independent low-cost screen adapter","exact comparison snapshot"],"outcomes":["new","duplicate","recurrence","held"]}
        out["capabilities"]["quality_gate"]={"status":"available","entry":"review claim/start/pass","requires":["trusted exact basis/candidate renders","reference SHA256","receipt SHA256"],"render_adapter":"configured static argv" if project.cfg.get("quality_v1",{}).get("adapter") else "built-in named scenes"}
        out["capabilities"]["scoped_research_comparison"]={
            "status":"available","entry":"research claim/start/finish",
            "requires":["independent screen receipt","fixed dependency guard","V3 complete consulted Issue attestation only for relaxed finish"],
            "limits":"Only verified unrelated screen-to-duplicate transitions with unchanged Issue sources. Shared Issue reference parser + explicit consulted set; ambiguous/foreign/unknown strict fallback; screen, older guards and legacy research remain strict."}
        out["installation"]["verify"] += ["python tests/workflow_test.py","python tests/research_guard_references_test.py","python tests/research_guard_rehearsal_test.py","python tests/research_guard_test.py"]
    if project.cfg.get("quality_v1"):
        out["capabilities"]["async_quality_capture"]={
            "status":"available" if project.cfg.get("quality_async_v1") else "optional",
            "requires":["trusted local capture and shared private model/evidence store","serialized quality-ready CAS"],
            "entry":"tick claim -> quality-render -> quality-ready -> start",
            "enabled":bool(project.cfg.get("quality_async_v1")),"receipt_required":True}
        out["installation"]["verify"].append("python tests/quality_async_test.py")
    out["capabilities"]["workflow_monitor"] = {
        "status":"available","entry":"python -m studio.monitor --capabilities / python -m launcher.monitor_service",
        "requires":["complete read-only queue/receipt snapshot","prior monitor state"],
        "actual_instances":"local process inventory via component_host --runtime-out; external adapters require connection",
        "diagnosis":"output.diagnose contains changed/new/reminder anomaly evidence; no automatic launch",
        "launches_llm":False,"mutates_board":False}
    out["capabilities"]["human_notification_policy"]={
        "status":"available","entry":"python -m studio.human_notify --capabilities",
        "requires":["trusted monitor input","private project-specific notification state",
                    "trusted host decision/milestone signal adapter","claim with unique attempt generation and confirmed delivery receipts"],
        "notification_delivery":"requires_host_adapter","sends_messages":False,
        "mutates_board":False}
    out["installation"]["verify"].append("python tests/human_notify_test.py")
    out["capabilities"]["durable_work_chat"] = {
        "status":"available","entry":"durable-start / durable-observe / durable-callback / durable-status",
        "requires":["private durable_endpoints_v1 configuration","trusted connected host","existing producer CAS and receipt"],
        "registered_endpoints":len(project.cfg.get("durable_endpoints_v1",{})),
        "provider_connected":None,"launches_provider":False,
        "trusted_producer_session":"python -m studio.producer_session --config PRIVATE --live",
        "history_proof":"full first-parent or process-local verified immutable anchor with live owner receipt/source ref recheck",
        "actual_execution":"fresh host-attested observations only; not queue claims"}
    out["capabilities"]["completion_chain"]={
        "status":"available","entry":"studio.producer_session JSONL complete-and-dispatch",
        "requires":["sole trusted live producer","actual host terminal evidence","existing structured callback","explicit dispatch policy"],
        "durable_next":"one verified one-shot intent; host delivers once",
        "native_next":"verified claim only; explicit existing start required",
        "never_retries_uncertain":True,"launches_provider":False,"final_adoption":False,
        "connector_planner":"existing single-transition research-only contract; no implicit chain support"}
    out["installation"]["verify"].append("python tests/completion_session_test.py")
    out["installation"]["verify"].extend(["python tests/durable_cli_test.py","python tests/durable_session_test.py","python tests/durable_origin_test.py","node tests/connector_control_test.js"])
    out["capabilities"]["human_review_ui"]={"status":"available","entry":"launcher.review_viewer","read_only":True,"requires":["local private viewer access","fresh queue/monitor and evidence snapshots"]}
    out["capabilities"]["doctor"]={"status":"available","entry":"studio.doctor","launches_llm":False}
    out["installation"]["verify"] += ["python tests/monitor_test.py","node tests/monitor_connector_test.js","python tests/monitor_service_test.py"]
    if project.component:
        out["capabilities"]["owner_ledger_v4"] = dict(
            status="optional", entry="migrate-ledger", automatic_migration=False,
            requires=["owner-authorized producer", "drained v3", "private local witness store"],
            ticket_states=["open","blocked","resolved","duplicate"],
            asynchronous_display="python -m studio.display_worker",
            early_release="static typed mesh vertices with verified replay only",
            remote_metadata_writer=False, final_adoption=False)
    if project.workflow:
        out["capabilities"]["additional_inspection"] = dict(
            status="available",entry="register-inspection",model_edit=False,
            fields=["basis","perspective","inputs"],input_directory="inspection-inputs-v1")
        out["capabilities"]["incremental_findings"] = dict(
            status="available", entry="report-finding", repair="reconcile-finding",
            provider_requires="trusted active inspection adapter", model_edit=False)
    return out
