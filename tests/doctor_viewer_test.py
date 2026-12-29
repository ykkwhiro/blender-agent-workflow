"""Offline tests. No external role providers, GitHub or production data."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, UTC, timedelta
from hashlib import sha256
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from studio.project import load
from studio.doctor import inspect
from launcher.review_viewer import render

class DoctorViewer(unittest.TestCase):
    def test_schema_vs_runtime(self):
        project=load()
        now=datetime.now(UTC).isoformat()
        result=inspect(ROOT/"config/example-whole.json",roles={k:[sys.executable] for k in project.capacity},runtime={"project":project.identity,"observed_at":now,"coverage":"complete","mode":"normal","actors":[]},monitoring={"at":now,"read_only":True,"metrics":{"project":project.identity,"snapshot_status":"verified"}})
        c=result["checks"]
        self.assertEqual(c["configuration"]["status"],"verified")
        self.assertEqual(c["role_schema"]["status"],"verified")
        self.assertEqual(c["provider_execution"]["status"],"unknown")
        self.assertEqual(c["runtime_observation"]["status"],"verified")
        self.assertEqual(c["monitor"]["status"],"verified")
        self.assertNotEqual(c["repository"]["status"],"verified")
        self.assertFalse(result["ready"])
    def test_escape_and_freshness(self):
        p=load(); now=datetime.now(UTC).isoformat()
        q={"repo":p.repository,"seq":1,"status":"busy","active_jobs":[{"issue":"1","role":"worker","state":"running"}],"queue":[{"issue":"1","title":"<script>alert(1)</script>"}]}
        m={"at":now,"metrics":{"repository":p.repository,"project":p.identity,"seq":1,"snapshot_status":"verified","actual_running":3}}
        text=render(q,m,project=p)
        self.assertIn("&lt;script&gt;",text)
        self.assertNotIn("<script>",text)
        self.assertIn("実稼働数: 3",text)
        self.assertIn("実稼働数: 不明",render(q,m|{"at":"2000-01-01T00:00:00+00:00"},project=p))
        self.assertIn("実稼働数: 不明",render(q,m|{"metrics":m["metrics"]|{"seq":2}},project=p))
    def test_png_validation(self):
        p=load(); q={"repo":p.repository}; png=b"\x89PNG\r\n\x1a\nfixture"
        with tempfile.TemporaryDirectory() as t:
            (Path(t)/"sample.png").write_bytes(png)
            e={"comparisons":[{"view":"VIEW_A","reference":{"file":"sample.png","sha256":sha256(png).hexdigest()},"latest":{"file":"sample.png","sha256":"wrong"},"previous":{"file":"../sample.png","sha256":sha256(png).hexdigest()}}]}
            out=render(q,evidence=e,project=p,image_root=t)
            self.assertIn("data:image/png;base64,",out);self.assertIn("画像の検証に失敗",out);self.assertIn("画像パス不正",out)

    def test_current_basis_labels_and_timezone(self):
        from studio.api import sha,data
        from PIL import Image
        p=load()
        base={"commit":"a"*40,"model_sha256":"1"*64,"branch":"candidate/initial"}
        candidate={"commit":"b"*40,"model_sha256":"2"*64,"branch":"work/sample-"+"2"*32}
        now="2027-01-01T00:01:02+00:00"
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            for name in ("reference","old","candidate"):
                Image.new("RGB",(4,4),(80,120,160)).save(root/(name+".png"))
            def im(name):
                f=root/(name+".png")
                return {"file":str(f),"sha256":sha256(f.read_bytes()).hexdigest()}
            ref=im("reference")
            rec={"basis":base,"candidate":candidate,"conditions":[{"condition":{"name":"VIEW_A","reference":ref["file"],"reference_sha256":ref["sha256"]},"images":{"basis":im("old"),"candidate":im("candidate")}}]}
            q={"project":p.identity,"repo":p.repository,"basis":base,"basis_updated_at":"2026-12-31T22:00:00+00:00","quality_evidence":{"receipt":rec,"receipt_sha256":sha(data(rec)),"state":"held","at":now}}
            html=render(q,project=p,image_root=root,timezone="Asia/Tokyo",generated_at=now)
            self.assertIn("保留候補（未採用）",html)
            self.assertIn("<b>現在の作業基準</b>",html)
            self.assertNotIn("<b>最新</b>",html)
            self.assertIn("最終モデル更新: 2027-01-01 07:00:00 JST",html)
            self.assertIn("比較画像更新: 2027-01-01 09:01:02 JST",html)
            self.assertEqual(html.count("data:image/png;base64,"),3)
            approved=q|{"basis":candidate,"basis_updated_at":None,"quality_evidence":q["quality_evidence"]|{"state":"reviewed"}}
            html=render(approved,project=p,image_root=root,timezone="Asia/Tokyo")
            self.assertIn("現在の作業基準（独立レビュー合格）",html)
            self.assertIn("最終モデル更新: 2027-01-01 09:01:02 JST",html)
            mismatch=approved|{"basis":candidate|{"model_sha256":"3"*64}}
            self.assertIn("過去のレビュー合格候補（現基準ではない）",render(mismatch,project=p,image_root=root))
            self.assertIn("最終モデル更新: 不明",render(mismatch,project=p,image_root=root))
            invalid=q|{"quality_evidence":q["quality_evidence"]|{"receipt_sha256":"invalid"}}
            html=render(invalid,project=p,image_root=root)
            self.assertNotIn("保留候補（未採用）",html)
            self.assertNotIn("data:image/png;base64,",html)

if __name__=="__main__":unittest.main(verbosity=2)
