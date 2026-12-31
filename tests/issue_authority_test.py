from copy import deepcopy
from types import SimpleNamespace
from urllib.parse import urlsplit, parse_qs
import unittest
from studio.api import sha
from studio.issue_store import encode as legacy_encode
from studio.ledger import split
from studio.issue_authority import IssueAuthority, migration_plan, state, decode, encode

P = SimpleNamespace(identity="fixture", owner="tester", record_marker="<!-- old -->", record_label="Test")

def issue(n, stage="research-ready", priority="medium", title="issue"):
    return {"number":int(n), "title":title, "body":"問題の本文", "state":"open", "comments":0,
            "labels":[{"name":"workflow:"+stage},{"name":"priority:"+priority},{"name":"external"}]}

class Fake:
    def __init__(self, rows):
        self.rows={str(i["number"]):deepcopy(i) for i in rows}
        self.notes={n:[] for n in self.rows}
        self.calls=[]
        self.fail_patch=False

    def api(self, endpoint, method="GET", payload=None):
        self.calls.append((endpoint,method))
        n=endpoint.split("/")[1]
        if endpoint.endswith("/comments") and method=="POST":
            note={"id":len(self.notes[n])+1, "user":{"login":"tester"}, "body":payload["body"]}
            self.notes[n].append(note)
            self.rows[n]["comments"]+=1
            return deepcopy(note)
        if method=="PATCH":
            if self.fail_patch:
                self.fail_patch=False
                raise OSError("interrupted")
            self.rows[n]["labels"]=[{"name":x} for x in payload["labels"]]
            if "state" in payload:self.rows[n]["state"]=payload["state"]
        return deepcopy(self.rows[n])

    def pages(self, endpoint):
        self.calls.append((endpoint,"GET"))
        return deepcopy(self.notes[endpoint.split("/")[1]])

class TestIssueAuthority(unittest.TestCase):
    def test_migration_keeps_history_and_project_minimal(self):
        a={"issue":"1","seq":1,"event":"finish","state":"discovered","priority":1,
           "role":"research","reason":"原文をそのまま","study":{"findings":"研究結果"}}
        b=a|{"seq":2,"state":"ready","event":"finish","plan":{"method":"元の計画"}}
        h1=sha(legacy_encode(a,P).encode());h2=sha(legacy_encode(b,P).encode())
        board={"version":4,"project":"fixture","basis":{"commit":"old"},
               "active":{},"pending":None,"seq":2,"heads":{"1":h2},
               "ledger":{"events":{h2:split(b),h1:split(a)}},
               "research_sources_v1":{"1":[{"text":"資料原文"}]}}
        rows={"1":issue(1), "2":issue(2)}
        out=migration_plan(P,board,rows,deferred={"2"})
        self.assertEqual(out["project_current"],{"project":"fixture","basis":{"commit":"old"}})
        history=[decode(x) for x in out["issues"]["1"]["comments_to_append"]]
        self.assertEqual([r["event"] for r in history[:2]],[split(a),split(b)])
        self.assertEqual(history[2]["value"],[{"text":"資料原文"}])
        self.assertIn("workflow:edit-ready",out["issues"]["1"]["labels"])
        self.assertIn("priority:high",out["issues"]["1"]["labels"])
        self.assertIn("workflow:deferred",out["issues"]["2"]["labels"])
        with self.assertRaisesRegex(ValueError,"DRAIN"):
            migration_plan(P,board|{"active":{"job":"1"}},rows)

    def test_transition_recovers_without_duplicate_or_other_ticket_read(self):
        f=Fake([issue(1),issue(2)])
        a=IssueAuthority(f,"tester",serial_writer=True)
        f.fail_patch=True
        with self.assertRaises(OSError):
            a.transition(1,"research-ready","research-running","claim-1",{"actor":"worker"})
        self.assertEqual(state(f.rows["1"])[0],"research-ready")
        with self.assertRaisesRegex(ValueError,"RECOVERY_REQUIRED"):
            a.transition(1,"research-ready","research-running","different",{"actor":"other"})
        a.transition(1,"research-ready","research-running","claim-1",{"actor":"worker"})
        a.transition(1,"research-ready","research-running","claim-1",{"actor":"worker"})
        self.assertEqual(len(f.notes["1"]),1)
        a.transition(1,"research-running","plan-ready","study-1",{"text":"研究結果"})
        self.assertEqual(state(f.rows["1"])[0],"plan-ready")
        self.assertEqual(len(f.notes["1"]),2)
        self.assertTrue(all(x.startswith("issues/1") for x,_ in f.calls))
        self.assertEqual(f.rows["2"]["comments"],0)
        with self.assertRaisesRegex(ValueError,"SINGLE_WRITER"):
            IssueAuthority(f,"tester").transition(1,"plan-ready","plan-running","x",{})

    def test_ordinary_human_comment_is_not_state(self):
        f=Fake([issue(1)])
        f.notes["1"].append({"id":1,"user":{"login":"tester"},"body":"普通のコメント"})
        f.rows["1"]["comments"]=1
        a=IssueAuthority(f,"tester",serial_writer=True)
        a.transition(1,"research-ready","research-running","claim",{"actor":"a"})
        self.assertEqual(f.notes["1"][0]["body"],"普通のコメント")
        self.assertEqual(state(f.rows["1"])[0],"research-running")
