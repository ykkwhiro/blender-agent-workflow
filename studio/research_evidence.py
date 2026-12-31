"""Versioned, explicit evidence for specialist research. Prose is opaque."""
import re
import secrets

from . import inspection_inputs, research_guard as guard, ticket_links
from .api import data, need, sha

REGISTRY = "research_sources_v1"
MODE = "declared_v1"
FIELD = "research_evidence"
LIMIT = 384


def ids(values):
    need(type(values) is list and len(values) <= LIMIT and
         all(type(i) is str and re.fullmatch("[1-9][0-9]*", i) for i in values)
         and len(set(values)) == len(values), "RESEARCH_ISSUE_LIST")
    return set(values)


def ordered(values):
    return sorted(values, key=int)


def entry(value):
    need(type(value) is dict and set(value) - {"comparison_scope"} == {"references", "assets"},
         "RESEARCH_SOURCE_FIELDS")
    refs = ids(value["references"])
    manifest, _ = inspection_inputs.manifest(dict(version="research-v1", conditions="research",
                                                   assets=value["assets"]))
    result = dict(references=ordered(refs), assets=manifest["assets"])
    if "comparison_scope" in value:
        x = value["comparison_scope"]
        need(type(x) is dict and set(x) == {"issues","reason","snapshot"}
             and isinstance(x["reason"], str) and 0 < len(x["reason"].strip()) <= 512
             and isinstance(x["snapshot"], str) and re.fullmatch("[a-f0-9]{64}", x["snapshot"])
             and 1 <= len(ids(x["issues"])) <= 6, "INITIAL_COMPARISON_SCOPE")
        result["comparison_scope"] = dict(x, issues=ordered(x["issues"]))
    return result


def edge(before, after):
    """Registration changes no heads, approvals, active jobs or model pointer."""
    if REGISTRY not in before and REGISTRY not in after:
        return
    need(REGISTRY in after and type(after[REGISTRY]) is dict, "RESEARCH_REGISTRY_REMOVED")
    new = after[REGISTRY]
    if before.get(REGISTRY) == new:
        return
    need(before["version"] in (3, 4) and before.get(REGISTRY, {}).keys() <= new.keys()
         and re.fullmatch("[0-9a-f]{32}", after["transition"]), "RESEARCH_REGISTRY_EDGE")
    ids(list(new))
    for n, value in new.items():
        need(value == entry(value) and n not in value["references"], "RESEARCH_SOURCE")
    expected = dict(before, seq=before["seq"] + 1, transition=after["transition"])
    expected[REGISTRY] = new
    need(data(expected) == data(after), "RESEARCH_REGISTRY_MIXED_WRITE")


def check_files(q, assets):
    if assets:
        inspection_inputs.verify_files(q, {"inputs": {"assets": assets}})


def register(q, x):
    """Explicit host rollout. Existing claims and strict proofs keep their own format."""
    from . import durable
    need(q.project.workflow and q.project.component and q.rev and not q.research_only
         and not q.legacy and not q.missing, "RESEARCH_REGISTRY_PROJECT")
    need(set(x) == {"seq", "sources"} and type(x["seq"]) is int and x["seq"] == q.board["seq"]
         and type(x["sources"]) is dict, "RESEARCH_REGISTRY_REQUEST")
    visible = guard.visible(q)
    need(ids(list(x["sources"])) <= visible, "RESEARCH_SOURCE_UNKNOWN")
    updated = dict(q.board.get(REGISTRY, {}))
    for n, spec in x["sources"].items():
        need("ticket" not in q.info[n], "USE_TICKET_LINKS")
        v = entry(spec)
        need(set(v["references"]) <= visible - {n}, "RESEARCH_SOURCE_UNKNOWN")
        need("comparison_scope" not in v or q.board.get(REGISTRY,{}).get(n)==v,"RETIRED_COMPARISON_SCOPE")
        check_files(q, v["assets"])
        updated[n] = v
    durable.verify_migration_history(q.store, (q.rev, q.board, q.issues), drained=False)
    q.store.authorize()
    reply = dict(launch=False, run=False, sources_sha256=sha(data(updated)))
    if q.board.get(REGISTRY) == updated:
        return reply | dict(seq=q.board["seq"], replayed=True)
    board = dict(q.board, seq=q.board["seq"] + 1, transition=secrets.token_hex(16))
    board[REGISTRY] = updated
    edge(q.board, board)
    q.verify_snapshot()
    q._published_rev = q.store.commit(q.rev, board)
    q.board = board
    return reply | dict(seq=board["seq"], replayed=False)


def registered(post, x, revision):
    need(post.rev == revision, "RESEARCH_REGISTRY_REF")
    visible = guard.visible(post)
    for n in x["sources"]:
        source = post.board[REGISTRY][n]
        need({n, *source["references"]} <= visible and source == entry(x["sources"][n]),
             "RESEARCH_REGISTRY_READBACK")
        check_files(post, source["assets"])


def active(row):
    return (row.get("research_inputs") or {}).get("mode") == MODE


def graph(q, subject, incoming=None, *, roots=None):
    """Hash evidence as data. Follow outgoing structured links and canonical duplicates."""
    registry = q.sources
    visible = guard.visible(q)
    if roots is not None:
        visible.update(q.archived - set(q.outbox_hidden))
    # Old strict proofs included reverse duplicate links. Preserve their reader only.
    reverse = {}
    if not q.project.cfg.get("research_intake_v1"):
        for k,row in q.rows.items():
            if k in visible and row.get("match")=="duplicate":
                reverse.setdefault(guard.number(q.project,row.get("related")),set()).add(k)
    edges = {}
    todo = list(visible if roots is None else roots)
    while todo:
        k = todo.pop()
        if k in edges or k not in visible:
            continue
        if k in q.archived:
            q.info[k]  # explicit dependency, including links on the archived ticket
        edges[k] = set(registry.get(k, {}).get("references", []))
        edges[k].update(reverse.get(k,()))
        row = incoming if k == subject and incoming is not None else q.rows.get(k, {})
        if row.get("related") is not None or row.get("match") in ("duplicate", "recurrence"):
            target = guard.number(q.project, row["related"])
            edges[k].add(target)
        prior = row.get("plan_inputs") or {}
        if k != subject and prior.get("mode") == MODE:
            edges[k].update(prior["roots"])
        todo.extend(edges[k])
    hashes = {}
    for k in edges:
        d = q.info[k]
        row = incoming if k == subject and incoming is not None else q.rows.get(k, {})
        # The subject's own claim, plan, worker and judge are expected to change.
        fields = ("match", "related", "screen_source", "screening", "screen_target_signature")
        if k != subject:
            fields += guard.SEMANTIC + ("plan_inputs",)
        semantics = {f: row[f] for f in fields if f in row}
        resolved = k != subject and row.get("state") == "reviewed"
        hashes[k] = sha(data([d["source"], d["blocked"], resolved, semantics, registry.get(k),
                              sorted(edges[k], key=str)]))
    return hashes, edges


def closure(roots, edges):
    seen = set()
    todo = list(roots)
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        need(n in edges and len(seen) < LIMIT, "RESEARCH_REFERENCE_UNAVAILABLE")
        seen.add(n)
        todo.extend(edges[n] - seen)
    return ordered(seen)


def assets_for(q, selected):
    assets = {}
    for n in selected:
        for a in (ticket_links.resolve(q,n) or {}).get("assets", []):
            k = a["path"]
            need(k not in assets or assets[k] == a, "RESEARCH_MATERIAL_CONFLICT")
            assets[k] = a
    return [assets[k] for k in sorted(assets)]


def capture(q, row, comp):
    n = row["issue"]
    scoped = row.get("ticket_study")
    catalog, edges = graph(q, n, row if scoped else None, roots=[n] if scoped else None)
    required = closure([n], edges)
    assets = assets_for(q, required)
    check_files(q, assets)
    shown = [] if scoped else [guard.number(q.project,c["id"]) for c in comp["candidates"][:6]]
    shown = ordered((set(shown) | set(required)) - {n})
    prior = row.get("prior_plan")
    result = dict(mode=MODE, assignment=row["job"], issue=n,
                  basis=row["basis"], required=required, presented=shown, assets=assets,
                  display=guard.display(q, shown),
                  prior_plan_sha256=sha(data(prior)) if prior else None, catalog=catalog)
    if not scoped:
        result["comparison"]=row["comparison"]
    need(len(catalog) <= LIMIT and len(data(result)) <= 40000, "RESEARCH_CATALOG_LIMIT")
    return result


def valid_start(q, row):
    c = row["research_inputs"]
    snapshot, edges = graph(q, row["issue"], roots=c["catalog"])
    try:
        selected = closure([row["issue"]], edges)
        if assets_for(q,selected)!=c["assets"]:return False
        check_files(q, c["assets"])
    except ValueError:
        return False
    return (selected == c["required"] and set(c["presented"]) <= snapshot.keys()
            and guard.display(q, c["presented"]) == c["display"]
            and all(snapshot[k] == c["catalog"].get(k) for k in selected))


def describe(q, row, out):
    c = row["research_inputs"]
    contract = {k: c[k] for k in ("mode", "required", "presented", "assets", "prior_plan_sha256")}
    contract.update(sha256=sha(data(c)), available_issues=ordered(c["catalog"]),
                    directory=inspection_inputs.DIRECTORY,
                    instructions="Personally declare all consulted and cited issue IDs, including explicit "
                    "references in the text. Include the subject and required sources. Classify every "
                    "presented ID exactly once. Confirm all registered files by digest. Recheck the prior "
                    "plan if supplied. If anything is unknown, hold. Never copy a prior declaration.")
    if row.get("ticket_study"):
        # The stored proof still pins the explicitly linked inputs on the host.
        # A role must not be asked to claim it read other ticket records.
        contract.update(ticket_only=True, required=[row["issue"]], presented=[],
                        available_issues=[row["issue"]],
                        instructions="Read only the assigned ticket and its staged materials. "
                        "Declare only this issue in consulted_issues; cited_issues may contain "
                        "only this issue, and title_only_issues must be empty. "
                        "Verify all supplied artifacts and any prior plan by digest. "
                        "If inputs are insufficient, hold.")
    out.update(research_contract=contract,
               compare_issues={k:q.info[k]["title"] for k in contract["presented"] if k in q.info and k not in q.outbox_hidden},
               prior_plan=row.get("prior_plan"), prior_basis=row.get("prior_basis"))
    if row.get("ticket_study"):
        out["finish_fields"].remove("comparison")
    else:
        out.update(comparison=row["comparison"],comparison_candidates=[],
                   screen_match=row.get("match"),screen_related=row.get("related"))
    out["finish_fields"].append(FIELD)
    from . import research_finish
    # Share the underlying role fields and per-title one-of checks with legacy
    # templates. There is no legacy no-declaration option for new assignments.
    template = research_finish.template(out, dict(contract, dependencies=contract["available_issues"],
                                                 materials={"required": contract["required"]}))
    schema = out["finish_schema"] = template["finish_schema"]
    fields = schema["properties"]
    declaration = fields[FIELD] = fields.pop(research_finish.FIELD)
    declaration["description"] = contract["instructions"]
    props = declaration["properties"]
    props.update(cited_issues=dict(props["consulted_issues"]),
                 asset_sha256={"const": [a["sha256"] for a in c["assets"]]},
                 prior_plan_sha256={"const": c["prior_plan_sha256"]})
    declaration["required"] = list(props)
    fields.update(vertex_request={"type": "object"}, target={"type": "null"})
    if row.get("ticket_study"):
        fields.pop("target")
    if row.get("study_only"):
        out["finish_fields"]=["verdict","reason","reference",FIELD]
        for name in ("method","scope","operation_types","vertex_request"):
            fields.pop(name,None)
        fields["verdict"]={"enum":["studied","hold"]}
        schema["if"]["properties"]["verdict"]["const"]="studied"
        schema["then"]["required"]=out["finish_fields"]
    elif not ticket_links.acceptance(q.info[row["issue"]]):
        fields["acceptance"] = fields["method"]
        if row.get("ticket_study") or "ticket" in q.info[row["issue"]]:
            schema["then"]["required"].append("acceptance")
        if not row.get("ticket_study") or row.get("study"):
            contract["instructions"] += " Specify the target, measurement and pass criterion in acceptance, or hold."
    schema["additionalProperties"] = False
    return out


def proof(q, n, roots, shown):
    hashes, edges = graph(q, n, roots=set(roots)|set(shown))
    need(set(shown) <= hashes.keys(), "RESEARCH_TITLE_UNAVAILABLE")
    selected = closure(roots, edges)
    assets = assets_for(q, selected)
    check_files(q, assets)
    pin = {"files_sha256":sha(data(assets))} if any("ticket" in q.info[k] for k in selected) else {}
    return dict(mode=MODE, roots=ordered(roots), ids=selected, **pin,
                shown=shown, display=guard.display(q, shown),
                hash=sha(data({k:hashes[k] for k in selected})))


def prepare(q, row, x):
    """Invalid disclosure leaves the same job open for correction or explicit hold."""
    c = row["research_inputs"]
    a = x.get(FIELD)
    need(type(a) is dict and set(a) == {"sha256", "consulted_issues", "cited_issues",
         "title_only_issues", "complete", "asset_sha256", "prior_plan_sha256"}
         and a["complete"] is True and a["sha256"] == sha(data(c))
         and a["asset_sha256"] == [f["sha256"] for f in c["assets"]]
         and a["prior_plan_sha256"] == c["prior_plan_sha256"], "RESEARCH_DECLARATION_REQUIRED")
    used = ids(a["consulted_issues"])
    titles = ids(a["title_only_issues"])
    shown = set(c["presented"])
    if row.get("ticket_study"):
        need(used == {row["issue"]} and ids(a["cited_issues"]) <= used and not titles,
             "RESEARCH_DECLARATION_INCOMPLETE")
    else:
        need(set(c["required"]) <= used <= c["catalog"].keys() and ids(a["cited_issues"]) <= used
             and titles == shown - used, "RESEARCH_DECLARATION_INCOMPLETE")
    try:
        result = proof(q, row["issue"], used, c["presented"])
    except ValueError:
        return None
    selected = result["ids"]
    if row.get("ticket_study") and selected != c["required"]:
        return None
    if result["display"] != c["display"] or not set(selected) <= c["catalog"].keys():
        return None
    if result["hash"] != sha(data({k:c["catalog"][k] for k in selected})):
        return None
    if result.get("files_sha256") and result["files_sha256"]!=sha(data(c["assets"])):
        return None
    need(not titles.intersection(selected) and assets_for(q, selected) == c["assets"],
         "RESEARCH_ADDITIONAL_SOURCES_REQUIRED")
    q.verify_snapshot()
    return result


def current(q, row, expected):
    roots = ids(expected["roots"])
    need(row["issue"] in roots, "RESEARCH_PLAN_SUBJECT")
    return expected == proof(q, row["issue"], roots, expected["shown"])
