"""Trusted single-producer JSONL session; process-local proof cache only.

Start with the operator's private config. There is no server, socket, external
provider invocation or cache file. One caller sends one command at a time.
"""
import argparse,json,sys,subprocess
from time import monotonic
from .api import data,need,sha,unique
from .project import load
from .issue_store import GitHub
from .dispatch import Queue,ACTIONS,verified_handle,PostCommitUnknown
from .capabilities import describe
from .history_cache import ProofCache

class SessionGitHub(GitHub):
    def __init__(self,live,project,cache):
        super().__init__(live,project)
        self._proof_cache=cache
        self._proof_candidate=None
        self._proof_stats=None
        self.before_commit=None
        self._cas_ack=None
        self._committed=False
        self._committed_tip=None
        self._post_verified=False
        self._history_calls=0
        self._walking=False

    def api(self,endpoint,method="GET",payload=None):
        if self._walking:
            self._history_calls+=1
        return super().api(endpoint,method,payload)

    def state_history(self,revision):
        started=monotonic()
        first=last=self._history_calls
        history=super().state_history(revision)
        while True:
            try:
                self._walking=True
                item=next(history,None)
            finally:
                self._walking=False
            if self._history_calls-last>=100 or (item and not item[2] and self._history_calls-first>4):
                last=self._history_calls
                try:
                    print(f"history api={last-first} seconds={monotonic()-started:.2f}",file=sys.stderr,flush=True)
                except OSError:
                    pass  # A closed diagnostic stream cannot change the transaction.
            if item is None:return
            yield item

    def commit(self,previous,board):
        # Arm the journal only once queue validation has reached the write.
        if self.before_commit is not None:
            self.before_commit()
        tip=super().commit(previous,board)
        self._cas_ack=previous
        self._committed=True
        self._committed_tip=(tip,board["seq"],sha(data(board)))
        return tip

class ProducerSession:
    def __init__(self,config,live=False,research_only=False):
        self.config=config
        self.live=live
        self.research_only=research_only
        self._cache=ProofCache()
        self._seen_tips={}
        self._read_proof=None
    def _check_seen(self,queue,key):
        seen=self._seen_tips.get(key)
        if not seen:return
        rev,seq,bhash=seen
        need(queue.rev is not None,"DURABLE_HISTORY_ANCHOR_REF_MISSING")
        if queue.rev==rev:
            need(queue.board["seq"]==seq and sha(data(queue.board))==bhash,"DURABLE_SEEN_TIP_CONTENT")
            return
        need(queue.board["seq"]>seq,"DURABLE_SEEN_TIP_ROLLBACK")
        expected=queue.rev;counter=queue.board["seq"]
        for cur,b,parent in queue.store.state_history(queue.rev):
            need(cur==expected and b["seq"]==counter,"DURABLE_SEEN_TIP_CHAIN")
            if cur==queue.rev:need(data(b)==data(queue.board),"DURABLE_SEEN_TIP_CONTENT")
            if cur==rev:
                need(b["seq"]==seq and sha(data(b))==bhash,"DURABLE_SEEN_TIP_CONTENT")
                return
            need(counter>seq,"DURABLE_SEEN_TIP_FORK")
            expected=parent;counter-=1
        raise ValueError("DURABLE_SEEN_TIP_FORK")
    def _open(self,readonly,*,reuse=False):
        # Consume before I/O. Failures never leave a provisional proof behind.
        proof,self._read_proof=self._read_proof,None
        project=load(self.config)
        store=SessionGitHub(self.live and not readonly,project,self._cache)
        queue=Queue(store,research_only=self.research_only)
        known=self._cache.anchor
        refkey=(project.repository,project.state_ref)
        need(queue.rev is not None or not (refkey in self._seen_tips or (known and (not known.intact() or
             known.key[:2]==refkey))),"DURABLE_HISTORY_ANCHOR_REF_MISSING")
        self._check_seen(queue,refkey)
        if reuse and proof and not known and queue.rev==proof[0] and sha(data(project.cfg))==proof[1]:
            # Separate from the committed anchor. The verifier still rereads
            # the tip and checks live owner receipts and migration origins.
            store._proof_cache=ProofCache()
            store._proof_cache.anchor=proof[2]
        return project,store,queue,refkey
    def _one(self,action,payload,*,expected=None,confirm_claim=False,precheck=None,readback=None):
        readonly=action in ("queue","check","durable-status")
        need(readonly or self.live or action in ("repair-created","migrate-ledger"),"USE_QUEUE_FOR_READ_ONLY")
        from . import durable
        incoming = action=="durable-observe" and payload.get("state")=="terminal"
        ingress = durable.terminal_ingress(payload) if incoming else None
        project,store,queue,refkey=self._open(readonly,reuse=action=="tick")
        queue._terminal_ingress = ingress
        if expected is not None:
            need((project.identity,queue.rev,queue.board["seq"],sha(data(queue.board)),sha(data(project.cfg)))==expected,
                 "COMPLETION_SNAPSHOT_CHANGED")
        if precheck is not None:precheck(queue)
        # Record the verified read even if the subsequent action is readonly;
        # do not promote a proof anchor without a confirmed CAS/readback.
        original_tip=(queue.rev,queue.board["seq"],sha(data(queue.board))) if queue.rev else None
        try:out=verified_handle(queue,action,payload,confirm_claim=confirm_claim,readback=readback)
        except BaseException:
            # An acknowledged commit is a known tip even when final receipt
            # verification failed; refusing later rollback does not authorize it.
            if store._committed_tip:self._seen_tips[refkey]=store._committed_tip
            raise
        if store._committed_tip:self._seen_tips[refkey]=store._committed_tip
        elif original_tip:self._seen_tips[refkey]=original_tip
        # Only a confirmed CAS and successful fresh readback of its new tip,
        # owner receipts and full/anchored history can promote the proof.
        if store._proof_candidate and store._post_verified and store._committed:
            self._cache.anchor=store._proof_candidate
        if store._proof_stats:out["history_proof"]=store._proof_stats
        return out
    def snapshot(self,expected=None):
        # A chain always proves the complete current history before reusing a
        # snapshot. No caller-supplied board, cache, chosen Issue or next job.
        from . import durable
        project,store,q,key=self._open(True,reuse=True)
        tip=(project.identity,q.rev,q.board["seq"],sha(data(q.board)),sha(data(project.cfg)))
        if expected is not None:need(tip==expected,"COMPLETION_SNAPSHOT_CHANGED")
        need(not q.pending_promotion,"PROMOTION_RECONCILE_REQUIRED")
        need(not q.legacy and not q.missing,"COMPLETION_QUEUE_UNCONFIRMED")
        if q.rev:durable.verify_migration_history(store,(q.rev,q.board,q.issues),drained=False)
        if q.rev:self._seen_tips[key]=tip[1:4]
        if q.board["version"]==4 and self._cache.anchor is None and store._proof_candidate:
            self._read_proof=(q.rev,tip[4],store._proof_candidate)
        return q,tip
    def last_tip(self,project):
        key=(project.repository,project.state_ref)
        tip=self._seen_tips.get(key)
        need(tip is not None,"COMPLETION_NO_CONFIRMED_TIP")
        return (project.identity,*tip,sha(data(project.cfg)))
    def execute(self,command):
        from .completion import ACTIONS as COMPLETION_ACTIONS,execute
        need(type(command) is dict and set(command)=={"action","payload"}
             and command["action"] in [*ACTIONS,*COMPLETION_ACTIONS] and type(command["payload"]) is dict,"SESSION_COMMAND")
        action=command["action"];payload=command["payload"]
        if action=="capabilities":return describe(load(self.config))
        if action in COMPLETION_ACTIONS:return execute(self,action,payload)
        return self._one(action,payload)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--config",required=True)
    p.add_argument("--live",action="store_true");p.add_argument("--research-only",action="store_true")
    a=p.parse_args();session=ProducerSession(a.config,a.live,a.research_only)
    for line in sys.stdin:
        try:out=session.execute(json.loads(line,object_pairs_hook=unique))
        except PostCommitUnknown as e:out=e.result
        except (ValueError,TypeError,KeyError,IndexError,OSError,AttributeError,RuntimeError,subprocess.TimeoutExpired) as e:
            out={"error":str(e),"launch":False,"run":False}
        print(data(out).decode(),flush=True)

if __name__=="__main__":main()
