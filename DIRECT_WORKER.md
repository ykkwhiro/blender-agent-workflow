# Direct worker after screening (native trusted host)

Enable `"direct_worker_v1": true` in a workflow_v1 project configuration after
stopping the old launcher, deploying this controller and a compatible **native**
worker role command. The flag is an operating policy, excluded from project
identity: existing ticket/quality/lock/basis records need no rewrite. The old
behavior remains default when absent. Switch back only after draining planning
jobs; existing researched ready records and in-flight workers remain unchanged.
Do not enable while an enabled durable worker endpoint exists: the current
one-shot provider delivery/terminal callback contract cannot change a read-only
sandbox to a writer in mid-turn. It requires a separately reviewed continuation
adapter. Other durable roles and existing standard research/worker flow remain
available when configured.

Flow: inspection -> durable Issue -> independent duplicate screen -> worker
planning (same role capacity, no edit grant), exact first-parent authenticated screen claim/start/finish proof captured at first direct admission, cached owner receipt validation at every continuation, strict claim/start current model
verification, then one of:

* `prepare-worker`: same job/actor, compare the issued exact basis and comparison,
  current issue source, canonical and linked dependency inputs (unrelated ticket changes do not invalidate the plan; ambiguous source references retain strict all-visible source, semantic and state comparison including later arrivals; ambiguous/unknown newly cited ticket references never authorize editing); state sequence check and CAS.
  Provide reference, method, scope and operation_types. Typed static selectors
  may be used, or `dynamic_vertices` with `vertex_request` using the configured
  validated mesh and vertex list, topology, bounds and adjacency halo. A known
  whole-only model's configured scopes remain exclusive. Component/hybrid
  workers cannot auto-escalate to whole_blend: use the existing explicit
  specialized research path for separate approval. Unsupported operation/scope
  is rejected; there is no fallback or edit permission.
* A conflict returns the same ticket to ready, with the validated plan and no
  grant. It remains ineligible until conflicting reservation releases, and can
  then be normally reassigned on the same current basis only after validating the same linked dependency and operation footprint at reservation, and again before edit start. An unrelated change never forces another review. A new basis or actual related change requires
  revalidation. Planning basis or actual related dependency stale releases the planning lane for
  a new plan, not another duplicate screen unless canonical evidence is invalid. Existing source edits require a new screen (or explicit release
  if a job is active). Unknown writes stop and must reconcile.
* `finish` with `verdict: research` and a reason transfers the same ticket to
  `research_wait`. The specialist must differ from its planner and existing
  independent screen. The regular research -> ready -> grant -> review path
  then runs unchanged. `hold` releases it as held.

The job starts with `planning:true`, `allow_edit:false`, empty scope/resources,
no candidate branch and null grant. The role adapter must enforce actual read-only
workspace permissions during this planning turn (the dispatcher alone does not
sandbox arbitrary role commands). The trusted local host passes a job/role
request and only invokes an editing continuation after a confirmed `edit_ready`
CAS, exact readback and non-null grant. There is no additional ticket or worker
instance allocation; the same logical worker actor/job receives a new native
process turn. A provider command must not mutate production state itself.

Local host planning response examples, excluding all controller identity fields:

```
{"prepare":{"reference":"reference and observed mismatch","method":"local edit and acceptance tests","scope":["existing_scope"],"operation_types":["material"]}}
{"verdict":"research","reason":"requires specialized material investigation"}
{"verdict":"hold","reason":"no correctable discrepancy found"}
```

For `dynamic_vertices`, include a configured `vertex_request` in prepare. If reading other Issues during planning, declare their numeric IDs in `consulted_issues`; actual references must be among the captured linked inputs. A newly discovered relevant external dependency requires fresh planning/specialist investigation rather than an unverified edit. Manual
trusted CLI callback `prepare-worker --live --config ...` includes job, thread,
expected_seq, basis and comparison exactly as returned by the confirmed start.
Check `edit_ready`, grant, job identity and `allow_edit` before performing edits.
`run`/`launch` remain false for the reservation callback itself: it is not a new
worker claim or physical process launch. `check` never grants edit rights.
Scope insufficiency uses existing same-ticket `extend` with current grant; direct
static component plans may include explicitly requested additional operation
types supported by the extended scope; dynamic extension preserves model
binding and operation type. Every grant rotation invalidates the previous grant.
The ordinary patch validation, protected geometry/dependencies, independent
quality capture and review receipt, promotion CAS and human final approval rules
remain in force.

Verify `python tests/direct_worker_host_test.py` for native process continuation and uncertain response spool retention, then `python tests/direct_worker_test.py` with Blender and the isolated fake
GitHub CLI, then inspect capabilities/queue before use on real projects. This is
not a claim that an external provider endpoint is connected or that its process
sandbox was verified. Production project inputs are intentionally absent from
this neutral fixture.
