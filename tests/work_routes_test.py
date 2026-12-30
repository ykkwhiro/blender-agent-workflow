"""Isolated data-only route tests, plus real dispatcher CLI with local test storage."""
import unittest
import research_guard_rehearsal_test as local
from completion_session_test import Completion
from studio.api import data, jsonfile
from studio.project import Project
from studio.work_routes import formats


def routes(owner, role="inspection", actor="fixture-inspector", **updates):
    item=dict(mode="native", thread=actor, role=role, project=owner.identity,
              enabled=True, **formats(role))
    return {actor:item | updates}


class Config(unittest.TestCase):
    def setUp(self):
        self.t=local.ResearchGuard()
        self.t.setUp()
        self.addCleanup(self.t.doCleanups)
        self.cfg=self.t.project.cfg

    def waiting(self):
        before=self.t.path.read_bytes()
        a=self.t.call("tick")
        self.assertEqual(a["status"],"waiting_for_work_route")
        self.assertFalse(a["run"] or a["launch"] or a["active_jobs"] or a["next"])
        self.assertEqual(a["inspection_events"][0]["state"],"waiting")
        self.assertEqual(self.t.path.read_bytes(),before)

    def test_absent(self):
        self.waiting()
        for value in (None,{},[],{"actor":{}}):
            self.cfg["work_routes_v1"]=value
            self.waiting()

    def test_wrong_role(self):
        self.cfg["work_routes_v1"]=routes(self.t.project,"worker")
        self.waiting()

    def test_project_and_formats(self):
        for key,value in [("project","e"*64),("enabled",False),("enabled",1),
                          ("thread",None),("thread",""),("mode","invalid"),
                          ("input","worker.job.v1"),("output","research.finish.v1")]:
            self.cfg["work_routes_v1"]=routes(self.t.project,**{key:value})
            self.waiting()

    def test_all_mandatory(self):
        for key in next(iter(routes(self.t.project).values())):
            table=routes(self.t.project)
            del table["fixture-inspector"][key]
            self.cfg["work_routes_v1"]=table
            self.waiting()

    def test_endpoint_ambiguous(self):
        self.cfg["work_routes_v1"]=routes(self.t.project)|routes(
            self.t.project,"screen","duplicate",thread="fixture-inspector")
        self.waiting()

    def test_durable_missing_or_mismatch(self):
        p=self.t.project
        self.cfg["work_routes_v1"]=routes(p,"inspection","durable-inspector",mode="durable",thread="work-a")
        self.waiting()
        for role,thread,enabled in [("inspection",None,True),("inspection","work-b",True),
                                    ("worker","work-a",True),("inspection","work-a",False)]:
            self.cfg["durable_endpoints_v1"]={"durable-inspector":dict(project=p.identity,role=role,
                                                                       thread=thread,enabled=enabled)}
            self.waiting()

    def test_independent_role_and_busy(self):
        self.t.issue(1,"[高] first","first")
        self.t.issue(2,"[低] second","second")
        self.cfg["capacity"]["screen"]=2
        self.cfg["work_routes_v1"]=routes(self.t.project,"screen","fixture-screen")
        a=self.t.call("tick")
        self.assertEqual(a["job"]["role"],"screen")
        self.assertEqual(a["work_assignment"]["actor"],"fixture-screen")
        b=self.t.call("tick")
        self.assertEqual(b["status"],"waiting_for_work_route")
        self.assertEqual(b["seq"],a["seq"])
        self.assertEqual(len(b["active_jobs"]),1)
        self.assertEqual({o["role"] for o in b["waiting_for_work_route"]},{"screen","inspection"})

    def test_all_roles(self):
        for role in self.t.project.roles:
            self.cfg["work_routes_v1"]=routes(self.t.project,role,"work-"+role)
            q=local.Queue(self.t.store)
            self.assertEqual([r["role"] for r in q.work_routes],[role])

    def test_unbound_historical_claim_cannot_run(self):
        self.t.issue(1,"[高] first","first")
        self.cfg["work_routes_v1"]=routes(self.t.project,"screen","work-screen")
        row={"state":"assigned","job":"older","role":"screen"}
        from studio.work_routes import pinned
        with self.assertRaisesRegex(ValueError,"WORK_ROUTE_CHANGED_OR_MISSING"):
            pinned(local.Queue(self.t.store), row)


class Producer(Completion):
    def register_routes(self,table):
        cfg=jsonfile(self.config)
        cfg["work_routes_v1"]=table
        self.assertEqual(Project(cfg).identity,self.project.identity)
        self.config.write_bytes(data(cfg))

    def setup_wait(self):
        self.register_routes(routes(self.project))
        initial=self.claim_role("inspection")
        who=self.start_job(initial,"fixture-inspector")
        self.cmd("finish",who|dict(findings=[]))
        self.register_routes({})
        request=dict(basis=self.base,perspective="overall",inputs=dict(
            version="v2",conditions="new independent observation",assets=[]))
        first=self.cmd("register-inspection",request)
        self.assertFalse(first["replayed"])
        return request,first

    def test_wait_and_connect_once(self):
        request,first=self.setup_wait()
        before=(self.root/"db").read_bytes()
        for _ in range(2):
            wait=self.cmd("tick",dict(allowed_roles=["inspection"]))
            self.assertEqual(wait["status"],"waiting_for_work_route")
            self.assertEqual(wait["waiting_for_work_route"][0]["event"],first["event"])
            self.assertEqual(wait["seq"],first["seq"])
            self.assertFalse(wait["active_jobs"] or wait["launch"] or wait["run"])
        self.assertEqual(before,(self.root/"db").read_bytes())
        self.session.close()
        self.session=None
        reg=routes(self.project,actor="fixture-next")
        self.register_routes(reg)
        a=self.cmd("tick")
        self.assertEqual(a["job"]["event"],first["event"])
        self.assertEqual(a["state"],"assigned")
        self.assertFalse(a["run"])
        self.assertEqual(a["seq"],first["seq"]+1)
        self.assertFalse(self.cmd("tick")["launch"])
        self.register_routes({})
        self.cmd("start",dict(job=a["job_id"],thread="fixture-next"),fail="WORK_ROUTE_CHANGED_OR_MISSING")
        self.register_routes(routes(self.project,actor="other"))
        self.cmd("start",dict(job=a["job_id"],thread="other"),fail="WORK_ROUTE_CHANGED_OR_MISSING")
        self.register_routes(reg)
        self.cmd("start",dict(job=a["job_id"],thread="wrong"),fail="WORK_ROUTE_MISMATCH")
        self.assertEqual(self.cmd("queue")["seq"],a["seq"])
        who=self.start_job(a,"fixture-next")
        self.cmd("finish",who|dict(findings=[]))
        self.assertTrue(self.cmd("register-inspection",request)["replayed"])
        end=self.cmd("tick")
        self.assertFalse(end["active_jobs"] or end["run"] or end["launch"])
        self.assertEqual([r["state"] for r in end["inspection_events"]],["complete","complete"])

    def test_completion_native_roles_do_not_invent_destination(self):
        self.register_routes(routes(self.project))
        a=self.claim_role("inspection")
        self.start_job(a,"fixture-inspector")
        payload=dict(findings=[dict(title="New symptom",problem="Fixture VIEW_A",
                                   reference="Frame 1",priority="高")])
        req=self.native(a["job_id"],"fixture-turn",payload,self.policy(native=["screen"]))
        result=self.cmd("complete-and-dispatch",req)
        self.assertTrue(result["completion_confirmed"])
        self.assertEqual(result["reason"],"waiting_for_work_route")
        self.assertFalse(result["launch"] or result["run"] or result.get("claim"))
        self.assertFalse(self.cmd("queue")["active_jobs"])
        self.register_routes(routes(self.project,"screen","screen-one"))
        assigned=self.cmd("tick")
        self.assertEqual(assigned["job"]["role"],"screen")
        self.assertEqual(assigned["work_assignment"]["actor"],"screen-one")

    def test_v4_completion_registered_native(self):
        request,first=self.setup_wait()
        self.cmd("migrate-ledger",self.cmd("migrate-ledger")["plan"])
        self.register_routes(routes(self.project)|routes(self.project,"screen","screen-one"))
        a=self.cmd("tick")
        self.assertEqual(a["job"]["event"],first["event"])
        self.start_job(a,"fixture-inspector")
        payload=dict(findings=[dict(title="Fixture",problem="Fixture VIEW_A",
                                   reference="Frame 1",priority="高")])
        req=self.native(a["job_id"],"new-turn",payload,self.policy(native=["screen"]))
        result=self.cmd("complete-and-dispatch",req)
        self.assertTrue(result["completion_confirmed"] and result["native_claim"])
        self.assertFalse(result["run"] or result["launch"])
        self.assertEqual(result["claim"]["work_assignment"]["actor"],"screen-one")
        state=self.cmd("queue")
        self.assertEqual(state["board_version"],4)
        self.assertEqual(len(state["active_jobs"]),1)
        self.assertEqual(state["active"]["state"],"assigned")
        self.assertTrue(self.cmd("register-inspection",request)["replayed"])

    def test_registered_durable_start_is_only_intent(self):
        self.register_routes(routes(self.project,actor="durable-inspection",mode="durable",
                                    thread="fixture-chat-inspection"))
        a=self.cmd("tick")
        req=self.admission(a,"durable-inspection")
        self.register_routes({})
        self.cmd("durable-start",req,fail="WORK_ROUTE_CHANGED_OR_MISSING")
        self.assertEqual(self.cmd("queue")["seq"],a["seq"])
        self.register_routes(routes(self.project,actor="durable-inspection",mode="durable",
                                    thread="fixture-chat-inspection"))
        # Stop at the local dispatcher contract. No delivery or observation.
        intent=self.cmd("durable-start",req)
        self.assertFalse(intent["durable_launch"]["provider_invoked"])
        self.assertTrue(intent["durable_launch"]["one_shot"])
        state=self.cmd("durable-status")
        self.assertEqual(state["actual_running_total"],None)
        self.assertEqual(state["actual_running_lower_bound"],0)

    def test_selected_worker_is_gated_before_reservation(self):
        table=(routes(self.project)|routes(self.project,"screen","screen-one")
               |routes(self.project,"research","research-a"))
        self.register_routes(table)
        a=self.claim_role("inspection")
        self.cmd("finish",self.start_job(a,"fixture-inspector")|dict(findings=[dict(
            title="Fixture",problem="Fixture VIEW_A",reference="Frame 1",priority="高")]))
        screen=self.claim_role("screen")
        self.cmd("finish",self.start_job(screen,"screen-one")|dict(
            comparison=screen["job"]["comparison"],verdict="different",target=None,reason="distinct"))
        self.research(self.claim_role("research"),"mat","-a")
        self.register_routes(table|routes(self.project,"worker","worker-a"))
        q=self.cmd("queue")
        n=screen["job"]["issue"]
        req=dict(issue=n,expected_seq=q["seq"],expected_head=q["ready_heads"][n],
                 reason="Select ready fixture")
        self.register_routes(table)
        wait=self.cmd("claim-ready",req)
        self.assertEqual(wait["status"],"waiting_for_work_route")
        self.assertFalse(wait["active_jobs"] or wait["launch"] or wait.get("grant"))
        self.assertEqual(wait["seq"],q["seq"])
        self.register_routes(table|routes(self.project,"worker","worker-a"))
        claim=self.cmd("claim-ready",req)
        self.assertEqual(claim["job"]["issue"],n)
        self.assertFalse(claim["run"] or claim.get("grant"))
        self.assertEqual(claim["work_assignment"]["actor"],"worker-a")

    def test_one_available_work_for_two_events(self):
        cfg=jsonfile(self.config)
        cfg["workflow_v1"]["perspectives"]=["front","side"]
        cfg["capacity"]["inspection"]=2
        cfg.pop("durable_endpoints_v1")
        self.config.write_bytes(data(cfg))
        self.project=Project(cfg)
        self.register_routes(routes(self.project))
        a=self.cmd("tick")
        waiting=self.cmd("tick")
        self.assertEqual(waiting["status"],"waiting_for_work_route")
        self.assertEqual(waiting["seq"],a["seq"])
        self.assertEqual(len(waiting["active_jobs"]),1)
        self.register_routes(routes(self.project)|routes(self.project,actor="second"))
        b=self.cmd("tick")
        self.assertNotEqual(a["job"]["event"],b["job"]["event"])
        self.assertNotEqual(a["work_assignment"]["actor"],b["work_assignment"]["actor"])
        self.assertEqual(len(self.cmd("queue")["active_jobs"]),2)

    def test_registered_durable_claim_only(self):
        self.register_routes(routes(self.project,actor="durable-inspection",mode="durable",
                                    thread="fixture-chat-inspection"))
        a=self.cmd("tick")
        self.assertTrue(a["launch"])
        self.assertFalse(a["run"] or a.get("durable_launch"))
        self.assertEqual(a["work_assignment"]["mode"],"durable")
        self.assertEqual(self.cmd("durable-status")["actual_running_total"],0)


if __name__=="__main__":
    unittest.main(defaultTest=["Config", "Producer.test_wait_and_connect_once",
                               "Producer.test_completion_native_roles_do_not_invent_destination",
                               "Producer.test_registered_durable_claim_only",
                               "Producer.test_selected_worker_is_gated_before_reservation",
                               "Producer.test_one_available_work_for_two_events",
                               "Producer.test_v4_completion_registered_native",
                               "Producer.test_registered_durable_start_is_only_intent"],verbosity=2)
