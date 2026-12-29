"""Fast neutral Queue + actual durable local rehearsal; no production access."""
import copy,json,tempfile,unittest
from pathlib import Path
from dispatch_drill import ROOT,fixture
from rehearsal_store import Rehearsal
from studio.api import data
from studio.project import Project
from studio.issue_store import initial,decode
from studio.dispatch import Queue


class ResearchGuard(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        folder=Path(self.tmp.name);self.path=folder/"state.json"
        config=json.loads((ROOT/"templates/dispatch-component.json").read_text())
        config["model"]["root"]=str(folder)
        config["workflow_v1"]={"perspectives":["overall"],"max_findings":4}
        config["quality_v1"]={"conditions":[dict(name="front",scene="Fixture",camera="Camera",
                lighting="fixed",reference=str(folder/"ref.png"),reference_sha256="a"*64,percentage=100,samples=1)]}
        config["capacity"].update(inspection=1,screen=1);config["total_limit"]=6
        self.project=Project(config)
        self.path.write_bytes(data({"board":initial(self.project),"issues":{}}))
        self.store=Rehearsal(self.path,self.project)

    def call(self,action,**x):return Queue(self.store).handle(action,x)

    def issue(self,n,title,problem):
        r=fixture(n);r["user"]["login"]=self.project.owner;r["title"]=title
        r["body"]="状態：問題発見\n問題："+problem+"\n参照：fixture reference\n方針：localized"
        self.store.state["issues"][str(n)]=r;self.store.save()

    def screen(self,target=None,finish=True):
        a=self.call("tick",allowed_roles=["screen"]);who={"job":a["job_id"],"thread":"screen-"+a["issue"]}
        self.call("start",**who)
        x=who|dict(comparison=a["job"]["comparison"],verdict="same" if target else "different",
                   target=target,reason="fixture")
        if finish:return self.call("finish",**x)
        return a,x

    def setup_claim(self,explicit=False,reference=None):
        self.issue(1,"[低] far canonical","ZZZZZZZZZZ")
        self.issue(10,"[高] subject","ABCDEFGHIJKLMN target"+(" #1" if explicit else "")+(" "+reference if reference else ""))
        self.screen();self.screen()
        self.issue(2,"[中] far source","ZZZZZZZZZZ")
        for n in range(3,10):self.issue(n,"[低] close "+str(n),"ABCDEFGHIJKLMN "+str(n))
        r=self.call("tick",allowed_roles=["research"])
        self.assertEqual(r["issue"],"10")
        return r,{"job":r["job_id"],"thread":"subject-research"}

    def finish(self,r,who,ack=True,method="fixture",attestation=None):
        x=who|dict(comparison=r["job"]["comparison"],verdict="different",reason="fixture",reference="fixture",
                   method=method,scope=["left"],operation_types=["mesh_vertex"])
        if ack and r["job"].get("research_dependency_contract"):
            x["research_dependency_attestation"]={"sha256":r["job"]["research_dependency_contract"]["sha256"],
                "consulted_issues":r["job"]["research_dependency_contract"]["dependencies"],"complete":True}
        if attestation is not None:x["research_dependency_attestation"]=attestation
        return self.call("finish",**x)

    def test_relaxed_safe(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who)["state"],"ready")

    def test_before_start_pinned(self):
        r,who=self.setup_claim();self.screen("1");s=self.call("start",**who)
        self.assertTrue(s["run"]);self.assertEqual(s["job"]["comparison"],r["job"]["comparison"])
        self.assertEqual(self.finish(r,who)["state"],"ready")

    def test_direct_duplicate_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("10")
        self.assertEqual(self.finish(r,who)["event"],"stale_comparison")

    def test_explicit_canonical_dependency_reject(self):
        r,who=self.setup_claim(explicit=True);self.assertIn("1",r["job"]["research_dependency_contract"]["dependencies"])
        self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who)["event"],"stale_comparison")

    def test_same_repo_url_dependency_reject(self):
        reference=f"https://github.com/{self.project.repository}/issues/1#issuecomment-123"
        r,who=self.setup_claim(reference=reference)
        self.assertIn("1",r["job"]["research_dependency_contract"]["dependencies"])
        self.assertIn("1",r["job"]["compare_issues"])
        self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who)["event"],"stale_comparison")

    def test_formal_id_dependency_reject(self):
        r,who=self.setup_claim(reference=self.project.ticket("1"))
        self.assertIn("1",r["job"]["research_dependency_contract"]["dependencies"])
        self.assertIn("1",r["job"]["compare_issues"])
        self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who)["event"],"stale_comparison")

    def test_qualified_same_repo_dependency_reject(self):
        r,who=self.setup_claim(reference=self.project.repository+"#1")
        self.assertIn("1",r["job"]["research_dependency_contract"]["dependencies"])
        self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who)["event"],"stale_comparison")

    def test_structured_json_reference_dependency_reject(self):
        r,who=self.setup_claim(reference=json.dumps({"link":f"https://github.com/{self.project.repository}/issues/1"}))
        self.assertIn("1",r["job"]["research_dependency_contract"]["dependencies"])
        self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who)["event"],"stale_comparison")

    def test_structured_numeric_method_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who,method=json.dumps({"issue_number":1}))["event"],"stale_comparison")

    def test_nested_foreign_structured_finish_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        method=json.dumps({"issue":{"number":3,"repository":"foreign/repo"}})
        self.assertEqual(self.finish(r,who,method=method)["event"],"stale_comparison")

    def test_v1_guard_retains_strict_without_relaxation(self):
        from unittest.mock import patch
        with patch("studio.research_guard.VERSION",1):
            r,who=self.setup_claim()
        s=self.call("start",**who);self.assertTrue(s["run"]);self.assertNotIn("research_dependency_contract",s["job"])
        self.screen("1")
        self.assertEqual(self.finish(r,who)["event"],"stale_comparison")

    def test_undeclared_same_repo_url_finish_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who,method=f"relies on https://github.com/{self.project.repository}/issues/1")["event"],"stale_comparison")

    def test_unknown_ticket_prefix_finish_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who,method="uses ticket OTHER-1")["event"],"stale_comparison")

    def test_structured_related_issues_finish_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who,method=json.dumps({"related_issues":[1]}))["event"],"stale_comparison")

    def test_external_ticket_like_url_finish_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who,method="uses https://example.com/ticket/OTHER-1")["event"],"stale_comparison")

    def test_normal_external_research_url_ready(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        a=self.finish(r,who,method="uses https://example.com/research/paper-2024/reference-v2.html")
        self.assertEqual(a["state"],"ready")

    def test_incomplete_or_outside_attestation_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        g=r["job"]["research_dependency_contract"]
        self.assertEqual(self.finish(r,who,attestation={"sha256":g["sha256"],"complete":True,
            "consulted_issues":g["dependencies"]+["1"]})["event"],"stale_comparison")

    def test_incomplete_flag_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        g=r["job"]["research_dependency_contract"]
        self.assertEqual(self.finish(r,who,attestation={"sha256":g["sha256"],"complete":False,
            "consulted_issues":g["dependencies"]})["event"],"stale_comparison")

    def test_mandatory_presented_missing_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        g=r["job"]["research_dependency_contract"]
        ids=set(g["dependencies"])-{g["presented"][0]}
        self.assertEqual(self.finish(r,who,attestation={"sha256":g["sha256"],"complete":True,
            "consulted_issues":sorted(ids)})["event"],"stale_comparison")

    def test_old_sha_only_callback_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        g=r["job"]["research_dependency_contract"]
        a=self.call("finish",**who,comparison=r["job"]["comparison"],verdict="different",reason="fixture",
            reference="fixture",method="fixture",scope=["left"],operation_types=["mesh_vertex"],research_dependency_sha256=g["sha256"])
        self.assertEqual(a["event"],"stale_comparison")

    def test_undeclared_formal_id_finish_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who,method="relies on "+self.project.ticket("1"))["event"],"stale_comparison")

    def test_unresolved_foreign_reference_strict(self):
        r,who=self.setup_claim(reference="other/repository#1")
        self.assertNotIn("research_dependency_contract",r["job"])
        self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who)["event"],"stale_comparison")

    def test_unknown_reference_strict(self):
        r,who=self.setup_claim(reference="#9999")
        self.assertNotIn("research_dependency_contract",r["job"])
        self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who)["event"],"stale_comparison")

    def test_ambiguous_reference_strict(self):
        r,who=self.setup_claim(reference="Issue 1")
        self.assertNotIn("research_dependency_contract",r["job"])
        self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who)["event"],"stale_comparison")

    def test_missing_attestation_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who,False)["event"],"stale_comparison")

    def test_undeclared_issue_citation_reject(self):
        r,who=self.setup_claim();self.call("start",**who);self.screen("1")
        self.assertEqual(self.finish(r,who,method="relies on #1")["event"],"stale_comparison")

    def test_related_reference_change_reject(self):
        r,who=self.setup_claim();self.call("start",**who)
        d=r["job"]["research_dependency_contract"]["presented"][0]
        self.store.state["issues"][d]["body"]=self.store.state["issues"][d]["body"].replace("fixture reference","changed ref")
        self.store.save()
        self.assertEqual(self.finish(r,who)["event"],"stale_comparison")

    def test_screen_full_snapshot_strict(self):
        r,who=self.setup_claim();self.call("start",**who)
        s,x=self.screen("1",finish=False)
        row=self.store.state["issues"]["3"];row["body"]=row["body"].replace("ABCDEFGHIJKLMN","CHANGED")
        self.store.save()
        self.assertEqual(self.call("finish",**x)["event"],"stale_comparison")

    def test_new_duplicate_arrival_reject(self):
        r,who=self.setup_claim();self.call("start",**who)
        # New finding was not in frozen comparison cohort, but direct
        # relation to research subject must invalidate old input.
        self.issue(11,"[高] new evidence","new observation")
        self.screen("10")
        self.assertEqual(self.finish(r,who)["event"],"stale_comparison")


if __name__=="__main__":unittest.main(verbosity=2)
