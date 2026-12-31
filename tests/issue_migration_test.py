"""Explicit migration preview; never imported by the ordinary worker."""
from types import SimpleNamespace
import unittest
from studio.api import sha
from studio.issue_store import encode as legacy_encode
from studio.ledger import split
from studio.issue_authority import decode
from studio.issue_migration import migration_plan
from issue_authority_test import issue

P = SimpleNamespace(identity="fixture", owner="tester", record_marker="<!-- old -->", record_label="Test")


class TestIssueMigration(unittest.TestCase):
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

