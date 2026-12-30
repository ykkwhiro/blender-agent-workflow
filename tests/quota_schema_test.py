"""App-server fixture only. No provider account, credentials or model launch."""
import unittest
from codex_provider_test import Provider, sha_file
from studio.api import data


class Wire(Provider):
    def test_schema(self):
        inject = """
        snap=result['rateLimits']
        if mode=='notify_known_other':result['rateLimitsByLimitId']={'codex':snap,'other':dict(snap,limitId='other')}
        if mode=='bad_no_identity':result.pop('accountId')
        if mode=='bad_bool':snap['credits']['balance']=False
        if mode=='bad_tuple':snap['credits']['balance']=[0,[0],0]
        if mode=='bad_null':snap['credits']['balance']=None
        if mode=='bad_no_balance':del snap['credits']['balance']
        if mode=='bad_float':snap['credits']['balance']=0.0
        if mode=='bad_exponent':snap['credits']['balance']='1e-999999999'
        if mode=='bad_plan':snap['planType']='plus'
        if mode=='bad_no_plan':del snap['planType']
        if mode=='bad_changed_plan' and reads==2:snap['planType']='plus'
        if mode=='bad_nested':snap['ordinaryUsageAllowed']=False
        if mode=='bad_nested_id':snap['accountId']='other'
        if mode=='bad_top_plan':result['planType']='plus'
        if mode=='bad_alias':result['rateLimitsByLimitId']={'codex':snap,'other':dict(snap,primary={'usedPercent':100})}
        if mode=='bad_map_id':result['rateLimitsByLimitId']={'codex':dict(snap,limitId=None)}
        if mode=='safe_decimal':snap['credits']['balance']='0.000'
"""
        notify = """
            if mode=='notify_top_plan':p2['planType']='plus'
            if mode=='notify_null_plan':p2['planType']=None
            if mode=='notify_exact_plan':p2['planType']='prolite'
            if mode=='notify_credit_shadow':p2['credits']={'balance':'1'}
            if mode=='notify_map_other':p2['rateLimitsByLimitId']={'codex':v,'alt':dict(v,limitId='alt',accountId='other')}
            if mode=='notify_known_other':
                v['limitId']='other'
                p2['planType']='plus'
            if mode=='notify_bool':v['credits']['balance']=False
            if mode=='notify_missing_plan':del v['planType']
            if mode=='notify_plan':v['planType']='plus'
            if mode=='notify_other_account':p2['accountId']='other'
            if mode=='notify_alias':p2['rateLimitsByLimitId']={'codex':v,'alt':dict(v,primary={'usedPercent':99})}
            if mode=='notify_dual':p2['rateLimitsByLimitId']={'codex':dict(v,primary={'usedPercent':10})}
"""
        marker='            event("account/rateLimits/updated",p2)'
        altered=self.script.read_text().replace('        response(i,result)',inject+'        response(i,result)')
        self.assertIn(marker,altered)
        tmp=self.put(self.root/'variant.py',altered.replace(marker,notify+marker).encode())
        self.c.update(fixture_script=str(tmp),fixture_script_sha256=sha_file(tmp),
                      expected_plan_types=['prolite','plus'])
        self.put(self.root/"config.json",data(self.c))
        modes=("bad_bool","bad_tuple","bad_null","bad_no_balance","bad_float","bad_exponent",
               "bad_plan","bad_no_plan","bad_changed_plan","bad_nested","bad_nested_id","bad_top_plan","bad_alias","bad_map_id","notify_bool",
               "notify_missing_plan","notify_plan","notify_other_account","notify_alias","notify_dual",
               "bad_no_identity","notify_top_plan","notify_null_plan","notify_credit_shadow",
               "notify_map_other","notify_known_other","notify_exact_plan","safe_decimal","success")
        for i,mode in enumerate(modes,1):
            with self.subTest(mode=mode):
                _,w=self.request(mode,str(i),f"{i:032x}",f"{i+60:032x}")
                report=self.cli()[-1]
                self.cli(ok=False)
                count=w/'fixture-turn-count'
                sent=int(count.read_text()) if count.exists() else 0
                expected=mode in ("notify_exact_plan","safe_decimal","success")
                self.assertEqual(sent,int(expected))
                self.assertEqual(report['provider_invoked'],expected)


if __name__=="__main__":
    unittest.main(defaultTest="Wire.test_schema",verbosity=2)
