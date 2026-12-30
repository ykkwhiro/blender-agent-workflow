import unittest
from datetime import timedelta
import monitor_test as fixture
from studio.flow_metrics import distribution


class Metrics(fixture.MonitorTests):
    def test_distinct(self):
        self.research()
        _, who = self.start("worker", "writer")
        flow = self.report()["metrics"]["flow"]
        self.assertEqual(flow["roles"]["worker"], dict(limit=1, occupied=1, observed=None, actual=None))
        self.assertEqual(flow["timing"]["ready_to_claim"]["n"], 1)
        self.assertEqual(flow["events"]["worker_claims"], 1)
        actor = dict(job=who["job"], role="worker", state="running", thread="writer",
                     started_at=fixture.fmt(self.now - timedelta(seconds=1)))
        partial = self.report(runtime=self.runtime([actor], coverage="partial"))["metrics"]["flow"]
        self.assertIsNone(partial["roles"]["worker"]["actual"])
        self.assertEqual(partial["roles"]["worker"]["observed"], 1)
        full = self.report(runtime=self.runtime([actor]))["metrics"]["flow"]
        self.assertEqual(full["roles"]["worker"]["actual"], 1)
        self.assertEqual(full["timing"]["start_record_to_observed_start"]["n"], 1)
        self.advance(3700)
        self.assertEqual(self.report()["metrics"]["flow"]["events"]["claims"], 0)

    def test_planning(self):
        from studio.flow_metrics import report
        from studio.monitor import lock_start
        from types import SimpleNamespace
        def event(name, age, planning):
            return dict(job="same", role="worker", event=name, planning=planning,
                        at=fixture.fmt(self.now - timedelta(seconds=age)))
        rows = [event("claim", 120, True), event("start", 90, True)]
        self.assertIsNone(lock_start(rows, "same", self.now))
        rows.append(event("worker_prepared", 7, False))
        self.assertEqual(lock_start(rows, "same", self.now), self.now - timedelta(seconds=7))
        project = SimpleNamespace(roles=["worker"], capacity={"worker":1}, component=False, ready_backlog=1)
        q = SimpleNamespace(project=project, active_rows={}, options=[], ready_count=0, blocked={})
        metrics = report(q, {"1":rows}, [], dict(records={}, actual_running=None, observed_running=None), self.now)
        self.assertEqual(metrics["events"]["worker_prepared"], 1)
        self.assertEqual(metrics["events"]["whole_claims"], 1)
        self.assertEqual(metrics["timing"]["planning_to_decision"]["p50_s"], 83)

    def test_backlog(self):
        self.reset(hybrid=True, issues=(1,2,3))
        self.research()
        self.start("worker", "other")
        self.research(scope="right")
        q = self.report()["metrics"]["flow"]
        self.assertEqual(q["research_backlog"]["used"], 1)
        self.assertEqual(q["research_backlog"]["headroom"], 1)
        self.assertEqual(distribution(range(1,101)), dict(n=100, p50_s=50, p95_s=95))
        self.assertIsNone(distribution([])["p95_s"])


if __name__ == "__main__":
    unittest.main(defaultTest=["Metrics.test_distinct", "Metrics.test_backlog", "Metrics.test_planning"])
