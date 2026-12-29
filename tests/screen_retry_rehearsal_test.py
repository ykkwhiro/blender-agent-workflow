"""Real Queue state history: same canonical retry is research-only, never stale plan."""
import copy,unittest
from unittest.mock import patch
from research_guard_rehearsal_test import ResearchGuard
from studio.dispatch import Queue
from studio import screen_retry
from studio.api import sha,data
from studio.issue_store import encode

class RetryScreen(ResearchGuard):
    def setup_hold(self,legacy=False):
        self.issue(10,'[高] subject','screen source')
        if legacy:
            with patch.object(screen_retry,'subject_hash',return_value=None):self.screen()
        else:self.screen()
        a=self.call('tick',allowed_roles=['research']);self.assertEqual(a['job']['role'],'research')
        who={'job':a['job_id'],'thread':'researcher'}
        self.call('start',**who)
        result=self.call('finish',**(who|dict(comparison=a['job']['comparison'],verdict='hold',reason='policy needs work')))
        self.assertEqual(result['state'],'held')
        return Queue(self.store).rows['10']

    def retry(self,n='10',**kwargs):
        current=Queue(self.store).rows[n]
        return self.call('retry',issue=n,seq=current['seq'],reason='fresh research policy',**kwargs)

    def next_research(self):
        q=Queue(self.store)
        self.assertFalse(any(o['issue']=='10' and o['role']=='screen' for o in q.options))
        a=self.call('tick',allowed_roles=['research']);self.assertEqual(a['issue'],'10')
        self.assertEqual(a['job']['role'],'research')
        self.assertEqual(a['job']['retry_reason'],'fresh research policy')
        who={'job':a['job_id'],'thread':'researcher'}
        s=self.call('start',**who);self.assertTrue(s['run'])
        self.assertFalse(s['job']['allow_edit']);self.assertFalse(s['grant'])
        return a,who

    def hold(self,a,who):
        return self.call('finish',**(who|dict(comparison=a['job']['comparison'],verdict='hold',reason='retry investigation')))

    def test_repeat_canonical_retry_no_screen(self):
        old=self.setup_hold();screen_seq=old['seq'];proof=None
        for _ in range(3):
            out=self.retry();self.assertEqual((out['state'],out['screen_reused']),('screened',True))
            retry=Queue(self.store).rows['10'];self.assertNotIn('plan',retry);self.assertNotIn('scope',retry)
            if proof:self.assertEqual(retry['screen_retry_proof'],proof)
            proof=retry['screen_retry_proof'];self.assertLess(proof['screen_seq'],screen_seq)
            a,who=self.next_research();self.assertNotEqual(a['job_id'],old['job'])
            self.assertEqual(a['job']['screen_match'],'new')
            self.assertEqual(self.hold(a,who)['state'],'held');old=Queue(self.store).rows['10']
        screens=[x for x in self.store.state['issues']['10']['notes'] if 'finish / screened' in x['body']]
        self.assertEqual(len(screens),1)
        print('PASS one actual screen and three fresh research starts',flush=True)

    def test_legacy_exact_source(self):
        self.setup_hold(legacy=True);self.assertTrue(self.retry()['screen_reused'])
        self.next_research()

    def test_plan_only_new_source(self):
        old=self.setup_hold();i=self.store.state['issues']['10'];i['body']=i['body'].replace('方針：localized','方針：new policy for research');self.store.save()
        self.assertTrue(self.retry()['screen_reused'])
        row=Queue(self.store).rows['10'];self.assertNotEqual(row['screen_source'],old['source'])
        self.assertEqual(row['screen_retry_proof']['original_source'],old['source'])
        a,who=self.next_research();self.assertEqual(a['job']['input_data']['proposal'],'new policy for research')
        self.hold(a,who);self.assertTrue(self.retry()['screen_reused'])

    def test_changed_problem_reference_or_notes_strict(self):
        for field in ('problem','reference','note'):
            with self.subTest(field=field):
                self.setUp();self.setup_hold()
                i=self.store.state['issues']['10']
                if field=='problem':i['body']=i['body'].replace('screen source','new symptom')
                elif field=='reference':i['body']=i['body'].replace('fixture reference','different reference')
                else:self.store.post('10','Changed symptom or evidence')
                self.store.save()
                out=self.retry();self.assertFalse(out['screen_reused']);self.assertEqual(out['state'],'discovered')
                self.assertTrue(any(o['issue']=='10' and o['role']=='screen' for o in Queue(self.store).options))

    def test_duplicate_not_resurrected_and_links_preserved(self):
        self.setup_hold()
        self.issue(11,'[高] duplicate','screen source');self.screen('10')
        d=Queue(self.store).rows['11'];self.assertEqual(d['state'],'duplicate')
        with self.assertRaisesRegex(ValueError,'DUPLICATE_RETRY_CANONICAL_ONLY'):self.retry('11')
        self.assertTrue(self.retry()['screen_reused'])
        self.assertEqual(Queue(self.store).rows['11'],d)
        a,_=self.next_research();self.assertEqual(a['job']['input_data']['duplicate_findings'][0]['issue'],'11')

    def test_unknown_or_damaged_history_strict(self):
        self.setup_hold();hist=self.store.state['history']
        # Falsify the historical screen start predecessor, not the current owner receipt.
        for seq,b in hist.items():
            if any(a['issue']=='10' for a in b['active'].values()) and b['pending'] and 'start / running' in b['pending']['body']:
                if '"role":"screen"' in b['pending']['body']:
                    b['active']={};break
        else:self.fail('screen start absent')
        self.store.save();self.assertFalse(self.retry()['screen_reused'])
        self.assertTrue(any(o['issue']=='10' and o['role']=='screen' for o in Queue(self.store).options))

    def test_recover_old_bare_retry(self):
        old=self.setup_hold();q=Queue(self.store)
        q.save({'issue':'10','job':old['job'],'state':'discovered','source':old['source'],'reason':'legacy retry'},"retry",{'poll':True})
        self.assertTrue(self.retry()['screen_reused']);self.next_research()

    def test_new_unscreened_or_uncertain_not_reused(self):
        self.issue(10,'[高] subject','screen source')
        a,x=self.screen(finish=False)
        out=self.call('finish',**(x|dict(verdict='uncertain',target=None,reason='uncertain')))
        self.assertEqual(out['state'],'held')
        self.assertFalse(self.retry()['screen_reused'])
        self.assertTrue(any(o['issue']=='10' and o['role']=='screen' for o in Queue(self.store).options))

    def test_retry_cas_stale_and_second_snapshot(self):
        r=self.setup_hold();q=Queue(self.store);before=copy.deepcopy(self.store.state)
        with self.assertRaisesRegex(ValueError,'NOT_RETRYABLE'):self.call('retry',issue='10',seq=r['seq']-1,reason='stale')
        source=self.store.snapshot
        def changed():
            ref,board,issues=source();issues=copy.deepcopy(issues);issues['10']['body']+=' altered';return ref,board,issues
        with patch.object(self.store,'snapshot',changed),self.assertRaisesRegex(ValueError,'SNAPSHOT_CHANGED'):
            q.handle('retry',{'issue':'10','seq':r['seq'],'reason':'new policy'})
        self.assertEqual(self.store.state,before)
        with patch.object(self.store,'commit',side_effect=ValueError('STALE')),self.assertRaisesRegex(ValueError,'STALE'):
            Queue(self.store).handle('retry',{'issue':'10','seq':r['seq'],'reason':'new policy'})
        self.assertEqual(self.store.state,before)
        self.assertTrue(self.retry()['screen_reused'])


    def test_recurrence_canonical_only_while_target_resolved(self):
        self.issue(1,'[低] historical','screen source')
        self.screen();self.store.state['issues']['1']['state']='closed';self.store.save()
        self.issue(10,'[高] recurrence','screen source');self.screen('1')
        row=Queue(self.store).rows['10'];self.assertEqual(row['match'],'recurrence')
        a,who=self.next_research_without_retry();self.hold(a,who)
        self.assertTrue(self.retry()['screen_reused'])
        a,who=self.next_research();self.hold(a,who)
        self.store.state['issues']['1']['state']='open';self.store.save()
        # The previous target is no longer resolved. Do not blindly retain recurrence.
        self.assertFalse(self.retry()['screen_reused'])
        self.assertTrue(any(o['issue']=='10' and o['role']=='screen' for o in Queue(self.store).options))

    def next_research_without_retry(self):
        a=self.call('tick',allowed_roles=['research']);self.assertEqual(a['issue'],'10')
        who={'job':a['job_id'],'thread':'researcher'}
        self.assertTrue(self.call('start',**who)['run'])
        return a,who

    def test_retry_reason_reference_preserved_in_guard(self):
        r=self.setup_hold()
        self.issue(1,'[低] related','another symptom');self.screen()
        for k in range(2,10):self.issue(k,'[低] near '+str(k),'screen source')
        out=self.call('retry',issue='10',seq=r['seq'],reason='investigate #1 as additional evidence')
        self.assertTrue(out['screen_reused'])
        a=self.call('tick',allowed_roles=['research']);self.assertEqual(a['issue'],'10')
        self.assertEqual(a['job']['retry_reason'],'investigate #1 as additional evidence')
        self.assertIn('1',a['job']['research_dependency_contract']['dependencies'])

    def test_new_working_basis_research_not_screen(self):
        original=self.setup_hold()
        prev,b,issues=self.store.snapshot();new=copy.deepcopy(b)
        new['seq']+=1;new['transition']='f'*32
        new['basis']=dict(new['basis'],commit='1'*40,branch=self.project.branch('1'*32))
        self.store.commit(prev,new)
        out=self.retry();self.assertTrue(out['screen_reused'])
        a,_=self.next_research();self.assertEqual(a['job']['base'],'1'*40)
        proof=Queue(self.store).rows['10']['screen_retry_proof']
        self.assertEqual(proof['screen_basis'],original['basis'])

    def test_orphan_owner_finish_not_history(self):
        self.issue(10,'[高] subject','screen source')
        a,x=self.screen(finish=False)
        self.call('finish',**(x|dict(verdict='uncertain',target=None,reason='uncertain')))
        real=Queue(self.store).rows['10']
        fake=dict(real,state='screened',match='new',related=None)
        self.store.post('10',encode(fake,self.project))
        result=self.retry();self.assertFalse(result['screen_reused'])

    def _cached_note(self,field):
        row=Queue(self.store).rows['10'];h=row['screen_retry_proof'][field]
        return next(c for c in self.store.state['issues']['10']['notes'] if sha(c['body'].encode())==h)

    def test_cached_three_receipts_edit_or_delete_blocks_queue(self):
        for field in ('receipt_sha256','start_receipt_sha256','assigned_receipt_sha256'):
            for action in ('edit','delete'):
                with self.subTest(field=field,action=action):
                    self.setUp();self.setup_hold();self.assertTrue(self.retry()['screen_reused'])
                    i=self.store.state['issues']['10'];c=self._cached_note(field)
                    if action=='edit':c['body']+=' edited'
                    else:i['notes'].remove(c);i['comments']-=1
                    self.store.save()
                    q=Queue(self.store)
                    self.assertEqual(q.blocked['10'],'screen_retry_proof_invalid')
                    self.assertFalse(any(o['issue']=='10' for o in q.options))
                    out=self.call('tick',allowed_roles=['research'])
                    self.assertFalse(out['launch'])

    def test_cached_receipt_mutation_after_claim_blocks_start_and_finish(self):
        for stage in ('start','finish'):
            with self.subTest(stage=stage):
                self.setUp();self.setup_hold();self.assertTrue(self.retry()['screen_reused'])
                a=self.call('tick',allowed_roles=['research']);who={'job':a['job_id'],'thread':'researcher'}
                if stage=='finish':self.assertTrue(self.call('start',**who)['run'])
                self._cached_note('start_receipt_sha256')['body']+=' edited';self.store.save()
                x=who if stage=='start' else who|dict(comparison=a['job']['comparison'],verdict='hold',reason='no')
                with self.assertRaisesRegex(ValueError,'SCREEN_RETRY_PROOF_INVALID'):self.call(stage,**x)

    def test_legacy_v1_cached_proof_needs_explicit_recovery(self):
        self.setup_hold();self.assertTrue(self.retry()['screen_reused'])
        q=Queue(self.store);r=copy.deepcopy(q.rows['10']);proof=r['screen_retry_proof']
        for k in ('version','start_receipt_sha256','assigned_receipt_sha256'):proof.pop(k)
        q.save(r,'retry',{'poll':True})
        self.assertEqual(Queue(self.store).blocked['10'],'screen_retry_proof_invalid')
        self.assertTrue(self.retry()['screen_reused'])
        self.assertEqual(Queue(self.store).rows['10']['screen_retry_proof']['version'],2)

    def test_invalid_claim_release_then_explicit_rescreen(self):
        self.setup_hold();self.assertTrue(self.retry()['screen_reused'])
        a=self.call('tick',allowed_roles=['research'])
        self._cached_note('receipt_sha256')['body']+=' edited';self.store.save()
        cur=Queue(self.store).rows['10']
        out=self.call('release',job=a['job_id'],seq=cur['seq'],reason='release unstarted invalid proof')
        self.assertEqual(out['state'],'held')
        self.assertFalse(self.retry()['screen_reused'])
        q=Queue(self.store);self.assertTrue(any(o['role']=='screen' and o['issue']=='10' for o in q.options))
if __name__=='__main__':unittest.main(defaultTest=[f'RetryScreen.{n}' for n in RetryScreen.__dict__ if n.startswith('test_')],verbosity=2)
