from copy import deepcopy
from urllib.parse import urlsplit, parse_qs
import unittest
import subprocess
import sys
from studio.issue_authority import IssueAuthority, state, decode, encode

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
        if endpoint.startswith("issues?"):
            q=parse_qs(urlsplit(endpoint).query)
            assert q["state"]==["open"] and q["per_page"]==["1"]
            assert q["sort"]==["created"] and q["direction"]==["asc"]
            wanted=set(q["labels"][0].split(","))
            result=[v for v in self.rows.values() if v["state"]=="open"
                    and wanted <= {x["name"] for x in v["labels"]}]
            result.sort(key=lambda i:i["number"])
            page=int(q["page"][0])-1
            return deepcopy(result[page:page+1])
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
    def test_fresh_runtime_does_not_import_or_read_legacy_history(self):
        # Fresh interpreter: forbid the old runner, ledger, history cache and
        # migration itself. No double-store or old history is available.
        script = """
import sys
import importlib.abc
class NoLegacy(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in {'studio.ledger','studio.issue_store','studio.durable',
                        'studio.history_cache','studio.dispatch','studio.producer_session',
                        'studio.issue_migration'}:
            raise AssertionError('Unexpected legacy import: ' + fullname)
sys.meta_path.insert(0, NoLegacy())
from issue_authority_test import Fake, issue
from studio.issue_authority import IssueAuthority, state
f=Fake([issue(1), issue(2,stage='held')] +
       [issue(i)|{'state':'closed'} for i in range(100,600)])
roles={'a':'research','b':'plan','c':'edit','d':'review'}
for actor in roles:
    a=IssueAuthority(f,'tester',serial_writer=True,worker_roles=roles)
    assert a.claim(actor,'1:'+actor)['issue']['number']==1
    a.finish(actor,1,'1:'+actor+'/result',{'verdict':dict(a='studied',b='ready',c='submitted',d='hold')[actor], 'reason':'fixture'})
assert state(f.rows['1'])[0]=='held'
assert all(endpoint.startswith('issues?') or endpoint.startswith('issues/1')
           for endpoint,_ in f.calls)
assert not f.notes['2']
"""
        subprocess.run([sys.executable, "-B", "-c", script], check=True)

    def test_label_only_update_has_no_history_reads_or_writes(self):
        f=Fake([issue(1),issue(2)])
        a=IssueAuthority(f,"tester",serial_writer=True)
        f.fail_patch=True
        with self.assertRaises(OSError):
            a.set_stage(1,"research-ready","research-running")
        self.assertEqual(state(f.rows["1"])[0],"research-ready")
        a.set_stage(1,"research-ready","research-running")
        a.set_stage(1,"research-ready","research-running")
        a.set_stage(1,"research-running","plan-ready")
        self.assertEqual(state(f.rows["1"])[0],"plan-ready")
        self.assertEqual(f.notes["1"],[])
        self.assertEqual(f.notes["2"],[])
        self.assertTrue(all(x == "issues/1" for x,_ in f.calls))
        self.assertEqual({x["name"] for x in f.rows["1"]["labels"]},
                         {"workflow:plan-ready","priority:medium","external"})
        with self.assertRaisesRegex(ValueError,"SINGLE_WRITER"):
            IssueAuthority(f,"tester").set_stage(1,"plan-ready","plan-running")

    def test_ordinary_human_comment_is_not_state(self):
        f=Fake([issue(1)])
        f.notes["1"].append({"id":1,"user":{"login":"tester"},"body":"普通のコメント"})
        f.rows["1"]["comments"]=1
        # A past record cannot override a manually changed Issue label.
        f.notes["1"].append({"id":2,"user":{"login":"tester"},"body":encode(
            {"kind":"legacy","issue":"1","event":{"state":"held"}})})
        f.rows["1"]["comments"]=2
        a=IssueAuthority(f,"tester",serial_writer=True,worker_roles={"a":"plan"})
        f.rows["1"]["labels"][0]["name"]="workflow:plan-ready"
        packet=a.claim("a","1:plan-claim")
        self.assertEqual(state(packet["issue"])[0],"plan-running")
        self.assertEqual(f.notes["1"][0]["body"],"普通のコメント")
        self.assertEqual(decode(f.notes["1"][-1]["body"])["kind"],"claim")

    def test_work_result_survives_failed_label_update_without_second_state(self):
        f=Fake([issue(1),issue(2,priority="high",stage="plan-ready")])
        workers={"a":"research","b":"plan"}
        a=IssueAuthority(f,"tester",serial_writer=True,worker_roles=workers)
        a.claim("a","1:claim")
        f.fail_patch=True
        with self.assertRaises(OSError):
            a.finish("a",1,"1:claim/result",{"text":"原文","verdict":"studied"})
        self.assertEqual(state(f.rows["1"])[0],"research-running")
        # A new process needs only the current Issue labels and its own work
        # records. No job ledger or previous process state is restored.
        b=IssueAuthority(f,"tester",serial_writer=True,worker_roles=workers)
        self.assertIsNone(b.choose("b"))
        b.finish("a",1,"1:claim/result",{"text":"原文","verdict":"studied"})
        b.finish("a",1,"1:claim/result",{"text":"原文","verdict":"studied"})
        self.assertEqual(state(f.rows["1"])[0],"plan-ready")
        self.assertEqual(len(f.notes["1"]),2)
        for note in f.notes["1"]:
            r=decode(note["body"])
            self.assertNotIn("from",r)
            self.assertNotIn("to",r)
            self.assertNotIn("state",r)
        self.assertEqual(b.claim("b","2:next")["issue"]["number"],2)


class TestFilteredAssignment(unittest.TestCase):
    def check(self, archived):
        rows=[issue(9,priority="low"),issue(15,priority="high"),issue(16,priority="high"),
              issue(7,stage="plan-ready",priority="medium"),issue(8,stage="held",priority="high")]
        rows += [issue(n, priority="high")|{"state":"closed"} for n in range(100,100+archived)]
        f=Fake(rows)
        a=IssueAuthority(f,"tester",serial_writer=True, worker_roles={"worker-one":"research","worker-two":"research","planner":"plan"})
        key=a.offer()["operation"]
        result=a.claim("worker-one",key)
        self.assertEqual(result["issue"]["number"],15)
        self.assertEqual(state(f.rows["15"])[0],"research-running")
        self.assertTrue(all(e.startswith("issues?") or e.startswith("issues/15") for e,_ in f.calls))
        self.assertTrue(all("per_page=1" in e for e,_ in f.calls if e.startswith("issues?")))
        self.assertIsNone(a.choose("planner"))
        self.assertEqual(len(f.notes["15"]),1)
        self.assertEqual(len(f.notes["16"]),0)
        self.assertEqual(len(f.notes["7"]),0)
        a.finish("worker-one",15,key+"/result",{"verdict":"hold","reason":"research"})
        second=a.claim("worker-two",a.offer()["operation"])
        self.assertEqual(second["issue"]["number"],16)
        return len(f.calls)

    def test_no_all_ticket_or_comment_listing_with_500_completed_tickets(self):
        self.assertEqual(self.check(0),self.check(500))

    def test_priority_medium_then_low_and_oldest(self):
        f=Fake([issue(1,priority="low"),issue(3,priority="medium"),issue(4,priority="medium")])
        a=IssueAuthority(f,"tester",serial_writer=True, worker_roles={"a":"research"})
        self.assertEqual(a.choose("a")["number"],3)
        self.assertTrue(all(endpoint.startswith("issues?") for endpoint,_ in f.calls))
        f.rows["3"]["state"]=f.rows["4"]["state"]="closed"
        self.assertEqual(a.choose("a")["number"],1)


class TestExplicitWorkerRoles(unittest.TestCase):
    def test_research_and_plan_are_separate_one_to_one_roles(self):
        f=Fake([issue(1), issue(2,stage="held")])
        workers={"A":"research","B":"plan","C":"edit","D":"review"}
        a=IssueAuthority(f,"tester",serial_writer=True,worker_roles=workers)
        with self.assertRaisesRegex(ValueError,"NOT_REGISTERED"):
            a.claim("unknown","unknown")
        self.assertIsNone(a.choose("B"))
        packet=a.claim("A","1:study-claim")
        self.assertEqual(packet["role"],"research")
        self.assertNotIn("task",packet)
        with self.assertRaisesRegex(ValueError,"ROLE_OR_ACTOR"):
            a.finish("B",1,"wrong",{"text":"not permitted"})
        a.finish("A",1,"1:study-claim/result",{"verdict":"studied","findings":"文献調査原文"})
        self.assertIsNone(a.choose("A"))
        packet=a.claim("B","1:plan-claim")
        self.assertEqual(packet["role"],"plan")
        self.assertEqual(packet["issue"]["number"],1)
        self.assertIn("文献調査原文",str(packet["comments"]))
        a.finish("B",1,"1:plan-claim/result",{"verdict":"ready","method":"方針原文"})
        packet=a.claim("C","1:edit-claim")
        self.assertEqual(packet["role"],"edit")
        a.finish("C",1,"1:edit-claim/result",{"verdict":"submitted","candidate":"fixture"})
        packet=a.claim("D","1:review-claim")
        self.assertEqual(packet["role"],"review")
        with self.assertRaisesRegex(ValueError, "APPROVAL_REQUIRED"):
            a.finish("D",1,"1:review-claim/result",{"verdict":"pass"})
        a.finish("D",1,"1:review-claim/result",{"verdict":"revise","result":"Adjust contrast"})
        self.assertEqual(state(f.rows["1"])[0],"held")
        self.assertEqual(f.rows["1"]["state"],"open")
        self.assertTrue(all(e.startswith("issues?") or e.startswith("issues/1") for e,_ in f.calls))
        self.assertEqual(f.rows["2"]["comments"],0)
        self.assertEqual([decode(n["body"])["result"]["role"] for n in f.notes["1"]],
                         ["research","research","plan","plan","edit","edit","review","review"])

    def test_worker_role_cannot_be_ambiguous(self):
        with self.assertRaisesRegex(ValueError,"ROLE_CONFIG"):
            IssueAuthority(Fake([]),"tester",worker_roles={"A":["research","plan"]})
