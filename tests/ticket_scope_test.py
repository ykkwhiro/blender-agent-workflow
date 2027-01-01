"""Exercise the native projection with real evidence and role bindings, offline."""
import sys
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launcher.ticket_context import context, material, result, ticket_context
from launcher.cold_handoff import stage
from studio import inspection_inputs, research_evidence as evidence
from studio.api import data, sha
from studio.dispatch import Queue


class TicketScope(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)/inspection_inputs.DIRECTORY
        folder.mkdir()
        (folder/"figure.png").write_bytes(b"linked")
        model = dict(root=temp.name, resources={"face":{"type":"shape_key"}})
        project = SimpleNamespace(cfg={"research_intake_v1":True}, repository="example/sample",
                                  branch=lambda job:"branch", scopes={"face":["face"]}, model=model,
                                  component=True, hybrid=False, whole=lambda scope:False)
        info = {k:dict(title=title, source=sha(k.encode()), blocked=None, problem="symptom",
                       reference=ref, proposal="suggestion", latest="history")
                for k,title,ref in [("1","subject","#2"),("2","source","figure.png"),
                                    ("3","unrelated","unused")]}
        sources = {"1":dict(references=["2"],links=[]), "2":dict(references=[],links=["figure.png"])}
        for k, source in sources.items():
            info[k]["ticket"] = source
        self.model = Path(temp.name)/"seed.blend"
        self.model.write_bytes(b"BLENDER fixture")
        basis = dict(commit="a"*40, model_sha256=sha(self.model.read_bytes()), branch="main")
        self.q = SimpleNamespace(project=project, info=info, issues={k:dict(notes=[]) for k in info},
                                 basis=basis, sources=sources, rows={}, outbox_hidden=set(),
                                 archived=set(), verify_snapshot=lambda:None)
        self.q.info["2"].update(title="OTHER_TITLE_SENTINEL", problem="OTHER_PROBLEM_SENTINEL", reference="OTHER_REFERENCE_SENTINEL")
        self.row = dict(issue="1", role="research", job="c"*32, source=info["1"]["source"],
                        basis=basis, base=basis["commit"], ticket_study=True, study_only=True)
        self.row["research_inputs"] = evidence.capture(self.q,self.row,None)

    def test_study_only_hides_linked_ticket_but_preserves_artifact_and_proof(self):
        job = Queue.job(self.q,self.row)
        job["grant"] = "private-credential"
        packet = ticket_context(job)
        self.assertEqual(packet,context(job))
        ctx = packet["context"]
        self.assertEqual(ctx["task"],"research")
        self.assertEqual(ctx["research"]["titles"],{})
        self.assertEqual(ctx["research"]["required"],["1"])
        self.assertEqual(ctx["research"]["presented"],[])
        self.assertEqual(set(ctx["sources"]),{"1"})
        self.assertEqual(set(job["role_inputs"]["subjects"]),{"1"})
        self.assertEqual(set(job["research_contract"]["available_issues"]),{"1"})
        self.assertEqual(self.row["research_inputs"]["required"],["1","2"])
        self.assertNotIn("method",ctx)
        for hidden in ("unrelated","history","callback","private-credential", "OTHER_TITLE_SENTINEL", "OTHER_PROBLEM_SENTINEL", "OTHER_REFERENCE_SENTINEL"):
            self.assertNotIn(hidden,data(ctx).decode())
        self.assertEqual(material(packet,"figure",lambda key:b"linked"),b"linked")
        with self.assertRaisesRegex(ValueError,"MATERIAL_CHANGED"):
            material(packet,"figure",lambda key:b"modified")
        answer = dict(verdict="studied",reason="findings",reference="paper",
                      research_evidence=dict(complete=True, consulted_issues=["1"],
                                             cited_issues=[], title_only_issues=[]))
        start = dict(job=job,run=True)
        action, bound = result(start,packet,answer)
        self.assertEqual(action,"finish")
        self.assertEqual(evidence.prepare(self.q,self.row,bound)["ids"],["1","2"])
        with self.assertRaisesRegex(ValueError,"RESEARCH_DECLARATION_INCOMPLETE"):
            incomplete = bound["research_evidence"]|dict(consulted_issues=["1","2"])
            evidence.prepare(self.q,self.row,bound|dict(research_evidence=incomplete))
        with self.assertRaisesRegex(ValueError,"ASSIGNED_TICKET_ONLY"):
            result(start,packet,answer|dict(research_evidence=dict(complete=True,consulted_issues=["1","2"],cited_issues=[],title_only_issues=[])))
        with self.assertRaisesRegex(ValueError,"MATERIAL_NOT_LISTED"):
            material(packet,"unrelated",lambda key:self.fail("Unbound source was read"))
        with self.assertRaisesRegex(ValueError,"HOST_FIELDS"):
            result(start,packet,answer|dict(grant="unexpected"))
        with self.assertRaisesRegex(ValueError,"RESEARCH_RESULT"):
            result(start,packet,answer|dict(verdict="ready"))

    def test_staged_work_folder_contains_only_assigned_input(self):
        job = Queue.job(self.q,self.row)
        packet = ticket_context(job)
        # This is the worker handoff, rather than the trusted producer job.
        with tempfile.TemporaryDirectory() as parent:
            handoff = stage(packet,self.model,lambda key:b"linked",Path(parent),reserve_bytes=0)
            self.assertEqual(handoff["status"],"ready")
            folder = handoff["folder"]
            self.assertEqual(set(f.name for f in folder.iterdir()),
                {"model.blend","context.json","prompt.txt",sha(b"linked")})
            actual = json.loads((folder/"context.json").read_text())
            self.assertEqual(actual,packet["context"])
            self.assertEqual(set(actual["sources"]),{"1"})
            self.assertNotIn("OTHER_", data(actual).decode())

    def test_producer_rechecks_hidden_dependency_without_revealing_it(self):
        job = Queue.job(self.q,self.row)
        packet = ticket_context(job)
        answer = dict(verdict="studied",reason="findings",reference="paper",
                      research_evidence=dict(complete=True,consulted_issues=["1"],
                                             cited_issues=[],title_only_issues=[]))
        _, bound = result(dict(job=job,run=True),packet,answer)
        self.q.info["2"]["source"] = sha(b"changed dependency")
        self.assertFalse(evidence.valid_start(self.q,self.row))
        self.assertIsNone(evidence.prepare(self.q,self.row,bound))

    def test_carry_verified_acceptance_in_the_same_ticket_only(self):
        job = Queue.job(self.q, self.row)
        prior = dict(method="Move left", reference="Front", acceptance="Edges match")
        job["prior_plan"] = prior
        job["research_contract"]["prior_plan_sha256"] = sha(data(prior))
        packet = ticket_context(job)
        self.assertEqual(packet["context"]["research"]["prior_plan"], prior)
        prior["acceptance"] = "Different"
        self.assertIn("prior_plan", ticket_context(job)["fields"])
        self.assertEqual(packet["context"]["research"]["prior_plan"]["acceptance"], "Edges match")

    def test_no_silent_truncation_or_combined_research(self):
        job = Queue.job(self.q,self.row)
        job["compare_issues"]["3"] = "unrelated"
        job["research_contract"]["presented"].append("3")
        self.assertEqual(context(job)["status"],"needs_input")
        self.assertEqual(ticket_context(job)["status"],"needs_input")
        job["research_contract"]["presented"].remove("3")
        job["role_inputs"]["files"]["extra"] = dict(path="other.png",sha256=sha(b"other"))
        job["role_inputs_sha256"] = sha(data(job["role_inputs"]))
        self.assertEqual(ticket_context(job)["status"],"needs_input")
        combined = Queue.job(self.q,self.row|dict(study_only=False))
        self.assertEqual(ticket_context(combined)["status"],"needs_input")

    def test_changed_or_unavailable_bindings_stop_projection(self):
        job = Queue.job(self.q,self.row)
        job["role_inputs"]["subjects"]["2"] = dict(source=sha(b"2"),materials=[],notes=["host history"])
        self.assertEqual(ticket_context(job)["status"],"needs_input")
        job["role_inputs_sha256"] = sha(data(job["role_inputs"]))
        self.assertEqual(ticket_context(job)["status"],"needs_input")
        self.q.sources["2"]["links"] = ["missing.png"]
        self.assertEqual(ticket_context(Queue.job(self.q,self.row))["status"],"needs_input")

    def test_planning_requires_the_completed_study(self):
        study = dict(reference="paper",findings="limits")
        job = Queue.job(self.q,self.row|dict(study_only=False, study=study))
        ctx = ticket_context(job)["context"]
        self.assertEqual(ctx["task"],"plan")
        self.assertEqual(ctx["study"],study)
        self.assertIn("acceptance",ctx["reply"]["required"])
        self.assertFalse(ctx["allow_edit"])
        del study["findings"]
        self.assertEqual(ticket_context(job)["status"],"needs_input")

    def test_edit_requires_an_actual_plan_and_reservation(self):
        proof = evidence.proof(self.q,"1",["1","2"],["2"])
        row = self.row|dict(role="worker",state="assigned",scope=["face"],requested_types=["shape_key"],
                            plan_inputs=proof,plan=dict(reference="paper",method="fix",acceptance="test"))
        job = Queue.job(self.q,row)
        packet = ticket_context(job)
        self.assertFalse(packet["context"]["allow_edit"])
        self.assertEqual(set(packet["context"]["sources"]),{"1"})
        self.assertEqual(material(packet,"figure",lambda key:b"linked"),b"linked")
        with self.assertRaisesRegex(ValueError,"NO_RESERVATION"):
            result(dict(job=job,run=True),packet,dict(result="done",evidence="ok"))
        self.assertEqual(ticket_context(job|dict(plan={}))["status"],"needs_input")
        self.assertTrue(ticket_context(Queue.job(self.q,row|dict(state="running")))["context"]["allow_edit"])

    def test_inspection_checks_registered_inputs(self):
        inputs, pin = inspection_inputs.manifest(dict(version="v1",conditions="inspect",assets=[]))
        job = dict(job="a",issue="inspection:b",event="b",base="c",model_sha256="d"*64,
                   role="inspection",perspective="front",inputs=inputs,inputs_sha256=pin)
        self.assertEqual(ticket_context(job)["context"]["task"],"inspection")
        inputs["conditions"] = "changed"
        self.assertEqual(ticket_context(job)["status"],"needs_input")


if __name__=="__main__":
    unittest.main()
