"""Actual CLI with fake private REST/CAS and neutral Blender fixture."""
import unittest
from role_filter_test import CLI
from workflow_test import Workflow, data, jsonfile
from dispatch_drill import fixture
from studio.issue_store import decode


class Guard(CLI,Workflow):
    def setup_cases(self,reference=None):
        # Canonical 1 is screened before claim, next screen 2 can merge into
        # it. Seven close research-neighbor symptoms are deliberately distinct.
        # Research subject 10, dependencies 3–9 excluding 1 and 2.
        a=self.claim_role("inspection")
        self.cmd("finish",self.start_job(a,"initial-inspector")|{"findings":[]})
        db=jsonfile(self.root/"db")
        def issue(n,title,problem):
            i=fixture(n);i["user"]["login"]=self.project.owner
            i["title"]=title;i["body"]="状態：問題発見\n問題："+problem+"\n参照：fixture reference\n方針：localized approach"
            db["issues"][str(n)]=i
        issue(1,"[低] Distant canonical","ZZZZZZZZZZ")
        issue(10,"[高] Subject","ABCDEFGHIJKLMN target"+(" "+reference if reference else ""))
        (self.root/"db").write_bytes(data(db))
        self.screen(10) # high priority first
        self.screen(1)
        # Keep canonical 1 screened but not selected when subject research claims.
        db=jsonfile(self.root/"db")
        issue(2,"[中] Distant duplicate","ZZZZZZZZZZ")
        for n in range(3,10):issue(n,"[低] Related candidate "+str(n),"ABCDEFGHIJKLMN "+str(n))
        (self.root/"db").write_bytes(data(db))
        r=self.filtered("tick",["research"])
        self.assertEqual(r["job"]["issue"],"10")
        g=r["job"]["research_dependency_contract"]
        if reference is None:self.assertNotIn("1",g["dependencies"]);self.assertNotIn("2",g["dependencies"])
        return r

    def duplicate(self,target):
        s=self.filtered("tick",["screen"])
        self.assertEqual(s["job"]["issue"],"2")
        sw=self.start_job(s,"screen-duplicate")
        a=self.cmd("finish",sw|dict(comparison=s["job"]["comparison"],verdict="same",target=target,reason="same symptom"))
        self.assertEqual(a["state"],"duplicate")
        return s

    def finish_research(self,r,who,attest=True,method="localized approach"):
        v=who|dict(comparison=r["job"]["comparison"],verdict="different",reason="fixture",
                   reference="fixture reference",method=method,scope=["mat"],operation_types=["material"])
        if attest:v["research_dependency_attestation"]={"sha256":r["job"]["research_dependency_contract"]["sha256"],
                    "consulted_issues":r["job"]["research_dependency_contract"]["dependencies"],"complete":True}
        return self.cmd("finish",v)

    def test_unrelated_screen_duplicate_during_research(self):
        r=self.setup_cases();who=self.start_job(r,"subject-research")
        self.duplicate("1")
        result=self.finish_research(r,who)
        self.assertEqual(result["state"],"ready")
        db=jsonfile(self.root/"db");row=decode(db["issues"]["10"]["notes"][-1]["body"],self.project)
        self.assertEqual(row["research_comparison_validation"]["unrelated_duplicates"],["2"])
        self.assertNotEqual(row["research_comparison_validation"]["original"],row["research_comparison_validation"]["current"])
        self.assertNotIn("research_guard",row)

    def test_unrelated_change_before_start_and_pinned_comparison(self):
        r=self.setup_cases();self.duplicate("1")
        who=dict(job=r["job_id"],thread="subject-research")
        started=self.cmd("start",who)
        self.assertTrue(started["run"]);self.assertEqual(started["job"]["comparison"],r["job"]["comparison"])
        self.assertEqual(started["job"]["research_dependency_contract"],r["job"]["research_dependency_contract"])
        self.assertEqual(self.finish_research(r,who)["state"],"ready")

    def test_no_attestation_retains_strict(self):
        r=self.setup_cases();who=self.start_job(r,"subject-research");self.duplicate("1")
        self.assertEqual(self.finish_research(r,who,False)["event"],"stale_comparison")

    def test_direct_duplicate_and_related_evidence_change_reject(self):
        r=self.setup_cases();who=self.start_job(r,"subject-research");self.duplicate("10")
        self.assertEqual(self.finish_research(r,who)["event"],"stale_comparison")

    def test_dependent_reference_change_without_comparison_hash_reject(self):
        r=self.setup_cases();who=self.start_job(r,"subject-research")
        dep=r["job"]["research_dependency_contract"]["presented"][0]
        db=jsonfile(self.root/"db")
        i=db["issues"][dep];i["body"]=i["body"].replace("fixture reference","new reference")
        (self.root/"db").write_bytes(data(db))
        self.assertEqual(self.finish_research(r,who)["event"],"stale_comparison")

    def test_screen_stays_strict_and_no_scope_assumption(self):
        r=self.setup_cases();who=self.start_job(r,"subject-research")
        # Unrelated source change accompanied by duplicate transition:
        # proof of source identity is absent, even though the actor attests.
        self.duplicate("1")
        db=jsonfile(self.root/"db")
        db["issues"]["2"]["body"]=db["issues"]["2"]["body"].replace("fixture reference","changed reference")
        (self.root/"db").write_bytes(data(db))
        self.assertEqual(self.finish_research(r,who)["event"],"stale_comparison")

    def test_same_repo_url_dependency_reject(self):
        ref=f"https://github.com/{self.project.repository}/issues/1"
        r=self.setup_cases(ref);self.assertIn("1",r["job"]["research_dependency_contract"]["dependencies"])
        self.assertIn("1",r["job"]["compare_issues"])
        who=self.start_job(r,"subject-research");self.duplicate("1")
        self.assertEqual(self.finish_research(r,who)["event"],"stale_comparison")

    def test_formal_ticket_id_dependency_reject(self):
        r=self.setup_cases(self.project.ticket("1"))
        self.assertIn("1",r["job"]["research_dependency_contract"]["dependencies"])
        self.assertIn("1",r["job"]["compare_issues"])
        who=self.start_job(r,"subject-research");self.duplicate("1")
        self.assertEqual(self.finish_research(r,who)["event"],"stale_comparison")

    def test_undeclared_url_finish_reject(self):
        r=self.setup_cases();who=self.start_job(r,"subject-research");self.duplicate("1")
        self.assertEqual(self.finish_research(r,who,method=f"relies on https://github.com/{self.project.repository}/issues/1")["event"],"stale_comparison")

    def test_unknown_ticket_prefix_finish_reject(self):
        r=self.setup_cases();who=self.start_job(r,"subject-research");self.duplicate("1")
        self.assertEqual(self.finish_research(r,who,method="uses ticket OTHER-1")["event"],"stale_comparison")

    def test_related_issues_json_finish_reject(self):
        r=self.setup_cases();who=self.start_job(r,"subject-research");self.duplicate("1")
        self.assertEqual(self.finish_research(r,who,method='{"related_issues":[1]}')["event"],"stale_comparison")

    def test_external_ticket_like_url_finish_reject(self):
        r=self.setup_cases();who=self.start_job(r,"subject-research");self.duplicate("1")
        self.assertEqual(self.finish_research(r,who,method="uses https://example.com/ticket/OTHER-1")["event"],"stale_comparison")

    def test_ordinary_external_research_url_ready(self):
        r=self.setup_cases();who=self.start_job(r,"subject-research");self.duplicate("1")
        self.assertEqual(self.finish_research(r,who,method="uses https://example.com/research/paper-2024/reference-v2.html")["state"],"ready")

if __name__=="__main__":
    unittest.main(defaultTest=["Guard.test_unrelated_screen_duplicate_during_research",
        "Guard.test_unrelated_change_before_start_and_pinned_comparison","Guard.test_no_attestation_retains_strict",
        "Guard.test_direct_duplicate_and_related_evidence_change_reject",
        "Guard.test_dependent_reference_change_without_comparison_hash_reject","Guard.test_screen_stays_strict_and_no_scope_assumption",
        "Guard.test_same_repo_url_dependency_reject","Guard.test_formal_ticket_id_dependency_reject",
        "Guard.test_undeclared_url_finish_reject","Guard.test_unknown_ticket_prefix_finish_reject",
        "Guard.test_related_issues_json_finish_reject","Guard.test_external_ticket_like_url_finish_reject",
        "Guard.test_ordinary_external_research_url_ready"],verbosity=2)
