"""Focused neutral reference grammar and conservative fallback coverage."""
import json,unittest
from dispatch_drill import ROOT
from studio.project import load
from studio.issue_refs import extract,AmbiguousIssueReference

class References(unittest.TestCase):
    def setUp(self):self.p=load()
    def test_same_repo_equivalent_forms(self):
        p=self.p;url=f"https://github.com/{p.repository}/issues/1"
        for value in ("#1","＃１",p.ticket("1"),p.ticket("1").lower(),f"{p.repository}#1",url,
                      url+"#issuecomment-123",url+"?tab=timeline",url.replace("https://",""),
                      f"https://api.github.com/repos/{p.repository}/issues/1",
                      {"link":json.dumps({"reference":url})},
                      json.dumps({"issue_number":1}),{"issue":{"number":1,"repository":p.repository}},
                      json.dumps({"link":url.replace("/","\\/")}).replace("\\\\/","\\/")):
            with self.subTest(value=value):self.assertEqual(extract(p,value,known={"1"}),{"1"})
    def test_fail_closed_ambiguity_and_foreign(self):
        p=self.p
        for value in ("foreign/repo#1","foreign/repo #1","https://github.com/foreign/repo/issues/1",
                      f"http://github.com/{p.repository}/issues/1",f"https://github.com/{p.repository}/pull/1",
                      f"https://github.com/{p.repository}/issues/01",
                      f"https://github.com/{p.repository}/issues/1#2",
                      f"https://github.com/{p.repository}/issues/1?other=foreign/repo%232",
                      "https://example.com/issue/1","https://example.com/page#1",
                      "#01","# 1","#1a","#1-2","#999","Issue No. 1","issues/1",
                      "https%3A%2F%2Fgithub.com%2Fforeign%2Frepo%2Fissues%2F1",
                      {"issue":{"number":1,"repository":"foreign/repo"}},
                      {"repository":"foreign/repo","reference":p.ticket("1")},
                      {"issue_id":1},"prefix {\"issue_number\":1} suffix"):
            with self.subTest(value=value):
                with self.assertRaises(AmbiguousIssueReference):extract(p,value,known={"1"})
    def test_v3_ticket_like_and_plural_schema(self):
        p=self.p
        for value in ("uses ticket OTHER-1","uses issue OTHER-A1","OTHER-1.","https://example.com/ticket/OTHER-1",
                      "https://example.com/OTHER-1","https://example.com/tasks/123",
                      {"related_issues":[2]},{"relatedIssueIds":[1]},{"unknown_issue_thing":[1]},
                      '{"relatedIssues":[1],"relatedIssues":[2]}',
                      "prefix {\"related_issues\":[1]} suffix"):
            with self.subTest(value=value):
                with self.assertRaises(AmbiguousIssueReference):extract(p,value,known={"1"})
        for value in ({"related_issues":[1]},{"relatedIssues":[1]},{"canonicalTicketNumbers":[1]},
                      {"linked_tickets":[p.ticket("1")]},{"target_issue":{"number":1}}):
            with self.subTest(value=value):self.assertEqual(extract(p,value,known={"1"}),{"1"})

    def test_ordinary_public_reference_urls(self):
        p=self.p
        for value in ("https://example.com/research/paper-2024/reference-v2.html",
                      "https://docs.blender.org/manual/en/latest/modeling/modifiers/index.html",
                      "https://arxiv.org/abs/2401.01234","https://doi.org/10.1000/xyz123"):
            with self.subTest(value=value):self.assertEqual(extract(p,value,known={"1"}),set())

    def test_non_issue_reference_ignored(self):
        self.assertEqual(extract(self.p,"https://example.com/reference.png","localized correction",{"asset":"local.artifact"},known={"1"}),set())

if __name__=="__main__":unittest.main(verbosity=2)
