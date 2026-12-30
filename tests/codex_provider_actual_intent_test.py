"""Actual local fixture GitHub CAS/ProducerSession; no external provider."""
import unittest,os,json,copy
from unittest.mock import patch
from screen_retry_cli_test import DurableRetry
from studio.producer_session import ProducerSession
from launcher.codex_provider_chain import current_intent
from studio.api import data,jsonfile

class ActualIntent(DurableRetry):
    def test_exact_retry_descriptor_and_revocation(self):
        self.setup_hold();old=self.record()
        self.assertTrue(self.cmd('retry',dict(issue='1',seq=old['seq'],reason='retry'))['screen_reused'])
        r=self.filtered('tick',['research']);req=self.admission(r,'durable-research')
        st=self.cmd('durable-start',req);self.assertTrue(st['run']);b=st['durable_launch']
        c={k:b[k] for k in ('project','actor','endpoint','role')}
        with patch.dict(os.environ,self.env,clear=True):
            session=ProducerSession(str(self.config),True)
            self.assertGreaterEqual(current_intent(session,c,st),st['seq'])
            q,_=session.snapshot();self.assertTrue(q.active_rows[b['job']]['screen_retry_proof'])
            db_path=self.root/'db';original=db_path.read_bytes()
            db=json.loads(original);db['issues']['1']['body']=db['issues']['1']['body'].replace('問題：','問題：changed before provider ')
            db_path.write_bytes(data(db))
            try:
                with self.assertRaisesRegex(ValueError,'PROVIDER_CURRENT_INPUT_CHANGED'):current_intent(session,c,st)
            finally:db_path.write_bytes(original)
            db=json.loads(original);oldid=self.screen_note_id('finish');issue=db['issues']['1']
            issue['notes']=[v for v in issue['notes'] if v['id']!=oldid];issue['comments']-=1;db_path.write_bytes(data(db))
            try:
                with self.assertRaisesRegex(ValueError,'PROVIDER_CURRENT_SCREEN_PROOF_INVALID'):current_intent(session,c,st)
            finally:db_path.write_bytes(original)
            for key,value in (('problem','tampered host launch input'),('source','0'*64)):
                with self.subTest(key=key):
                    altered=copy.deepcopy(st);altered['job']['input_data'][key]=value
                    with self.assertRaisesRegex(ValueError,'PROVIDER_CURRENT_JOB_DESCRIPTION_CHANGED'):current_intent(session,c,altered)
            for key,value in (('base','0'*40),('scope',['forged']),('model_sha256','0'*64)):
                with self.subTest(key=key):
                    altered=copy.deepcopy(st);altered['job'][key]=value
                    with self.assertRaisesRegex(ValueError,'PROVIDER_CURRENT_JOB_DESCRIPTION_CHANGED'):current_intent(session,c,altered)
            session.execute({'action':'durable-observe','payload':self.obs({k:b[k] for k in
                            ('project','actor','job','attempt','endpoint','start_receipt')},'not_delivered')})
            with self.assertRaises(ValueError):current_intent(session,c,st)
            print('PASS authentic intent; mutated problem/source/base/scope/model; source/proof revocation; consumed intent denied')

    def test_exact_actual_inspection_intent(self):
        r=self.claim_role('inspection');req=self.admission(r,'durable-inspection')
        st=self.cmd('durable-start',req);self.assertTrue(st['run']);b=st['durable_launch']
        c={k:b[k] for k in ('project','actor','endpoint','role')}
        # Inspection start uses an event descriptor but no top-level event.
        self.assertNotIn('event',st)
        with patch.dict(os.environ,self.env,clear=True):
            session=ProducerSession(str(self.config),True)
            self.assertGreaterEqual(current_intent(session,c,st),st['seq'])
            altered=copy.deepcopy(st);altered['job']['perspective']='tampered'
            with self.assertRaisesRegex(ValueError,'PROVIDER_CURRENT_JOB_DESCRIPTION_CHANGED'):current_intent(session,c,altered)
        print('PASS actual inspection intent with native reply schema; altered perspective denied')

if __name__=='__main__':
    unittest.main(defaultTest=['ActualIntent.test_exact_retry_descriptor_and_revocation','ActualIntent.test_exact_actual_inspection_intent'],verbosity=2)
