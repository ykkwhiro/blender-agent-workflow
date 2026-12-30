"""One-shot trusted Codex app-server stdio provider driver.

Only a verified producer host may supply launch/prompt inputs. The driver
never calls the queue, starts a second turn, reads credential files, logs
account identity, uses an API key, purchases credits, or grants approvals.
"""
from __future__ import annotations
import argparse
import base64
from copy import deepcopy
from datetime import UTC,datetime
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import stat
import subprocess
import sys
import threading
import time
from studio.api import data,sha,need,unique
from studio.durable import provider_receipt

VERSION=1
MAX_FRAME=4*1024*1024
MAX_PROMPT=1024*1024
HEX64=re.compile(r"[0-9a-f]{64}\Z")
HEX32=re.compile(r"[0-9a-f]{32}\Z")
IDENT=re.compile(r"[A-Za-z0-9_.:-]{1,125}\Z")
ROLES={"research","screen","inspection","worker","review"}
PERSONAL={"free","go","plus","pro","prolite","promax"}
BIND=("project","actor","job","attempt","endpoint","start_receipt")
OUTCOME={"completed":"completed","failed":"failed","interrupted":"cancelled"}


def stamp():return datetime.now(UTC).isoformat()
def iso_time(s):
    t=datetime.fromisoformat(s.replace("Z","+00:00"))
    need(t.tzinfo is not None,"TIME_OFFSET_REQUIRED");return t.astimezone(UTC)
def digest(s):return isinstance(s,str) and HEX64.fullmatch(s) is not None
def ident(s):return isinstance(s,str) and IDENT.fullmatch(s) is not None
def sha_file(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()


def private_dir(path):
    p=Path(path)
    st=p.lstat()
    need(p.is_absolute() and p.resolve()==p and stat.S_ISDIR(st.st_mode)
         and st.st_uid==os.geteuid() and not st.st_mode&0o077,"PRIVATE_DIRECTORY_REQUIRED")
    return p


def private_read(path,limit=MAX_FRAME):
    p=Path(path);before=p.lstat()
    need(stat.S_ISREG(before.st_mode) and before.st_uid==os.geteuid()
         and not before.st_mode&0o077 and before.st_nlink==1 and before.st_size<=limit,
         "PRIVATE_REGULAR_FILE_REQUIRED")
    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        st=os.fstat(f.fileno());need(os.path.samestat(before,st),"PRIVATE_FILE_CHANGED")
        b=f.read(limit+1);after=p.lstat()
        need(len(b)<=limit and os.path.samestat(st,after) and st.st_ctime_ns==after.st_ctime_ns,"PRIVATE_FILE_CHANGED")
    return b


def reject_constant(_):raise ValueError("PROVIDER_NONFINITE_JSON")
def finite_float(raw):
    v=float(raw);need(math.isfinite(v),"PROVIDER_NONFINITE_JSON");return v

def strict_json(raw):
    # Python accepts NaN/Infinity and overflowing scientific notation by
    # default, even though a canonical JSON receipt cannot encode those.
    obj=json.loads(raw,object_pairs_hook=unique,parse_constant=reject_constant,parse_float=finite_float)
    data(obj)  # canonical serialization also rejects unpaired surrogates
    return obj

def read_json(path):return strict_json(private_read(path))
def fsync_dir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY);os.fsync(fd);os.close(fd)


def atomic(path,value):
    p=Path(path);tmp=p.with_name(p.name+".tmp-"+str(os.getpid())+"-"+str(time.monotonic_ns()))
    raw=data(value)+b"\n"
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        with os.fdopen(fd,"wb") as f:f.write(raw);f.flush();os.fsync(f.fileno())
        os.replace(tmp,p);fsync_dir(p.parent)
    finally:
        if tmp.exists():tmp.unlink()


def immutable(path,raw):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as f:f.write(raw);f.flush();os.fsync(f.fileno())
    fsync_dir(path.parent)


def config(value):
    need(isinstance(value,dict) and value.get("version")==VERSION,"PROVIDER_CONFIG_VERSION")
    for k in ("project","expected_account_email_sha256","binary_sha256"):
        need(digest(value.get(k)),"PROVIDER_CONFIG_DIGEST")
    for k in ("actor","endpoint","model"):
        need(ident(value.get(k)),"PROVIDER_CONFIG_IDENTIFIER")
    need(value.get("role") in ROLES,"PROVIDER_CONFIG_ROLE")
    roots=[private_dir(value[k]) for k in ("worker_root","spool_root")]
    a,b=roots;need(a!=b and a not in b.parents and b not in a.parents,"PROVIDER_SOURCE_ISOLATION")
    need(isinstance(value.get("expected_plan_types"),list) and value["expected_plan_types"]
         and set(value["expected_plan_types"])<=PERSONAL,"PROVIDER_PERSONAL_PLAN_REQUIRED")
    if value.get("expected_account_id_sha256") is not None:
        need(digest(value["expected_account_id_sha256"]),"PROVIDER_ACCOUNT_BINDING")
    mode=value.get("mode");need(mode in ("app_server","fixture"),"PROVIDER_MODE")
    binary=Path(value["binary"]);need(binary.is_absolute() and binary.resolve()==binary and binary.is_file()
                                      and sha_file(binary)==value["binary_sha256"],"PROVIDER_BINARY_PIN")
    need(type(value.get("max_used_percent")) is int and 1<=value["max_used_percent"]<=95,
         "PROVIDER_QUOTA_HEADROOM")
    for k,lo,hi in (("rpc_timeout_s",1,120),("turn_timeout_s",5,14400),("launch_fresh_s",5,300)):
        need(type(value.get(k)) is int and lo<=value[k]<=hi,"PROVIDER_TIMEOUT")
    need(ident(value.get("bucket")),"PROVIDER_QUOTA_BUCKET")
    # This is an operator/host attestation, not a capability that this
    # driver can prove on an arbitrary OS. A live host must independently
    # demonstrate its process/file boundary before enabling the driver.
    iso=value.get("host_isolation")
    need(isinstance(iso,dict) and iso.get("verified") is True and digest(iso.get("evidence_sha256"))
         and isinstance(iso.get("receipt_path"),str),"PROVIDER_HOST_ISOLATION_UNVERIFIED")
    proof_path=Path(iso["receipt_path"]);parent=private_dir(proof_path.parent)
    need(parent!=a and a not in parent.parents,"PROVIDER_HOST_ISOLATION_UNVERIFIED")
    raw=private_read(proof_path)
    need(sha(raw)==iso["evidence_sha256"],"PROVIDER_HOST_ISOLATION_RECEIPT_HASH")
    proof=strict_json(raw)
    need(isinstance(proof,dict) and proof.get("version")==1 and proof.get("verified") is True
         and proof.get("source")=="trusted_host_deployment"
         and proof.get("mode")==mode and proof.get("binary_sha256")==value["binary_sha256"]
         and proof.get("worker_root")==str(a) and proof.get("spool_root")==str(b)
         and all(proof.get(k) is True for k in ("producer_credentials_inaccessible",
                 "producer_state_inaccessible","worker_spool_inaccessible","private_worker_workspace_only",
                 "official_builtin_provider_no_gateway")),"PROVIDER_HOST_ISOLATION_UNVERIFIED")
    if mode=="fixture":
        script=Path(value.get("fixture_script",""))
        need(script.is_absolute() and script.resolve()==script and script.is_file()
             and digest(value.get("fixture_script_sha256")) and sha_file(script)==value["fixture_script_sha256"],"FIXTURE_SCRIPT_PIN")
    return value


def binding_from_start(c,start):
    need(isinstance(start,dict) and start.get("run") is True and start.get("state")=="running"
         and (start.get("event")=="start" or c["role"]=="inspection" and start.get("event") is None)
         and not any(start.get(k) for k in ("error","unknown","reconcile"))
         and start.get("confirmed") is not False,"PROVIDER_VERIFIED_START_REQUIRED")
    launch=start.get("durable_launch");job=start.get("job")
    need(isinstance(launch,dict) and launch.get("one_shot") is True and launch.get("provider_invoked") is False
         and isinstance(job,dict),"PROVIDER_DURABLE_LAUNCH_REQUIRED")
    row={k:launch[k] for k in BIND}
    need(digest(row["project"]) and digest(row["start_receipt"]) and all(ident(row[k]) for k in BIND[1:5])
         and HEX32.fullmatch(row["job"]) and HEX32.fullmatch(row["attempt"]),"PROVIDER_BINDING")
    need(row["project"]==c["project"] and row["actor"]==c["actor"] and row["endpoint"]==c["endpoint"]
         and launch.get("role")==c["role"]==job.get("role") and start.get("job_id")==row["job"]==job.get("job")
         and start.get("seq")==launch.get("start_seq") and type(start.get("seq")) is int,
         "PROVIDER_BINDING_MISMATCH")
    allow=c["role"]=="worker"
    need(job.get("allow_edit") is allow and (not allow or ident(start.get("grant"))),"PROVIDER_EDIT_GRANT")
    return row


def verify_workspace(c,row,request):
    root=private_dir(c["worker_root"]);work=private_dir(root/row["attempt"])
    need(request.get("workspace")==str(work),"PROVIDER_WORKSPACE_BINDING")
    manifest=private_read(work/"input-manifest.json")
    need(digest(request.get("manifest_sha256")) and sha(manifest)==request["manifest_sha256"],"PROVIDER_MANIFEST_HASH")
    m=strict_json(manifest)
    need(isinstance(m,dict) and m.get("version")==1 and m.get("binding")==row
         and isinstance(m.get("files"),list),"PROVIDER_MANIFEST_BINDING")
    expected={}
    for f in m["files"]:
        need(isinstance(f,dict) and set(f)=={"path","sha256"} and digest(f["sha256"]),"PROVIDER_INPUT_FILE")
        p=Path(f["path"]);need(not p.is_absolute() and str(p)==f["path"] and p.parts
              and not any(k in ("..",".git",".codex",".ssh") for k in p.parts)
              and str(p)!="input-manifest.json" and str(p) not in expected,"PROVIDER_INPUT_PATH")
        expected[str(p)]=f["sha256"]
    actual={}
    for path in work.rglob("*"):
        st=path.lstat()
        need(path.resolve()==path and st.st_uid==os.geteuid(),"PROVIDER_WORKSPACE_UNSAFE")
        if stat.S_ISDIR(st.st_mode):continue
        need(stat.S_ISREG(st.st_mode) and st.st_nlink==1,"PROVIDER_WORKSPACE_UNSAFE")
        rel=str(path.relative_to(work))
        if rel!="input-manifest.json":actual[rel]=sha_file(path)
    need(actual==expected,"PROVIDER_INPUT_MANIFEST_CHANGED")
    return work


def verify_request(c,request,prompt):
    need(isinstance(request,dict) and request.get("version")==1,"PROVIDER_REQUEST")
    row=binding_from_start(c,request["verified_start"])
    now=datetime.now(UTC);at=iso_time(request["authorized_at"])
    need(0<=(now-at).total_seconds()<=c["launch_fresh_s"],"PROVIDER_LAUNCH_STALE")
    need(len(prompt)<=MAX_PROMPT and prompt and digest(request.get("prompt_sha256")) and sha(prompt)==request["prompt_sha256"],
         "PROVIDER_PROMPT_HASH")
    work=verify_workspace(c,row,request)
    return row,work


def account_gate(c,a,r):
    account=a.get("account") or {};email=account.get("email")
    need(a.get("requiresOpenaiAuth") is True and account.get("type")=="chatgpt"
         and isinstance(email,str) and sha(email.strip().casefold().encode())==c["expected_account_email_sha256"]
         and account.get("planType") in c["expected_plan_types"],"PROVIDER_ACCOUNT_NOT_CONFIRMED")
    # Snapshot fields outside their schema have no unambiguous limit owner.
    need(not ({"account","credits","primary","secondary","limitId","rateLimitReachedType",
               "spendControlReached"} & set(r)),"PROVIDER_QUOTA_ENVELOPE")
    account_id=r.get("accountId")
    need(type(account_id) is str and bool(account_id.strip())
         and account.get("accountId",account_id)==account_id
         and r.get("authMode","chatgpt")=="chatgpt","PROVIDER_ACCOUNT_NOT_CONFIRMED")
    if c.get("expected_account_id_sha256") is not None:
        need(isinstance(account_id,str) and sha(account_id.encode())==c["expected_account_id_sha256"],"PROVIDER_ACCOUNT_NOT_CONFIRMED")
    # The installed official schema reports backend ordinary-usage
    # permission. Never infer it from percentages or reset timestamps.
    need(r.get("ordinaryUsageAllowed") is True,"PROVIDER_ORDINARY_USAGE_NOT_CONFIRMED")
    need(r.get("planType",account["planType"])==account["planType"],"PROVIDER_PLAN_CHANGED")
    buckets=r.get("rateLimitsByLimitId");root=r.get("rateLimits")
    # An alternate bucket can have separate usage/credit limits but cannot
    # describe a different user or plan in this account snapshot.
    def identity(v):
        need(isinstance(v,dict) and v.get("accountId",account_id)==account_id
             and v.get("planType")==account["planType"]
             and v.get("ordinaryUsageAllowed",True) is True,"PROVIDER_QUOTA_IDENTITY")
    identity(root)
    def gate(v):
        need(isinstance(v,dict) and v.get("limitId")==c["bucket"] and v.get("rateLimitReachedType") is None and (v.get("spendControlReached") is None or v.get("spendControlReached") is False),
             "PROVIDER_QUOTA_NOT_CONFIRMED")
        need(v.get("planType")==account["planType"],"PROVIDER_PLAN_CHANGED")
        need(v.get("ordinaryUsageAllowed",True) is True
             and v.get("accountId",account_id)==account_id,"PROVIDER_QUOTA_NOT_CONFIRMED")
        credit=v.get("credits")
        need(isinstance(credit,dict) and credit.get("hasCredits") is False and credit.get("unlimited") is False,
             "PROVIDER_ZERO_PAID_CREDITS_NOT_CONFIRMED")
        balance=credit.get("balance")
        # Wire balances are decimal strings. bool, tuple encodings, null,
        # exponent tricks and floating-point underflow never establish zero.
        need(type(balance) is str and re.fullmatch(r"0(?:[.]0+)?",balance),
             "PROVIDER_ZERO_PAID_CREDITS_NOT_CONFIRMED")
        windows=[]
        for k in ("primary","secondary"):
            w=v.get(k)
            if w is None:continue
            need(isinstance(w,dict) and type(w.get("usedPercent")) is int
                 and 0<=w["usedPercent"]<c["max_used_percent"],"PROVIDER_QUOTA_HEADROOM")
            windows.append({"kind":k,"used_percent":w["usedPercent"]})
        need(windows,"PROVIDER_QUOTA_NOT_CONFIRMED")
        # Compare authorization-relevant evidence, not display names/times.
        return {"windows":windows,"plan_type":v.get("planType"),
                "spend_control":v.get("spendControlReached"),
                "balance_known":balance is not None}
    if isinstance(buckets,dict):
        need(all(ident(k) and type(v) is dict and v.get("limitId")==k
                 for k,v in buckets.items()), "PROVIDER_BUCKET_ID_CONFLICT")
        for v in buckets.values():identity(v)
        selected=gate(buckets.get(c["bucket"]))
        # A duplicate selected-bucket snapshot at the response root must
        # independently pass the same gate and agree on relevant evidence.
        # Only an explicitly identified *different* limit may be ignored.
        need(isinstance(root,dict) and ident(root.get("limitId")),"PROVIDER_ROOT_QUOTA_ID_UNKNOWN")
        if root["limitId"]==c["bucket"]:
            need(gate(root)==selected,"PROVIDER_QUOTA_SNAPSHOT_CONFLICT")
    else:
        need(buckets is None and isinstance(root,dict) and root.get("limitId")==c["bucket"],
             "PROVIDER_QUOTA_NOT_CONFIRMED")
        selected=gate(root)
    windows=selected["windows"]
    # No email/account identifier or reset-credit identifiers leave memory.
    return {"auth_mode":"chatgpt","account_match":True,"plan_type":account["planType"],
            "ordinary_usage_allowed":True,"zero_paid_credits":True,"bucket":c["bucket"],"windows":windows}


def quota_update(c,a,previous,update):
    """Validate a delta as a complete observation, preserving every assertion.

    Only account authorization may be inherited. A standalone selected
    snapshot replaces the old map. Another known bucket cannot replace the
    selected limit or suppress checking the notification envelope.
    """
    need(update.get("accountId",previous["accountId"])==previous["accountId"],
         "PROVIDER_ACCOUNT_CHANGED")
    root=update.get("rateLimits")
    need(isinstance(root,dict) and ident(root.get("limitId")),
         "PROVIDER_QUOTA_NOTIFICATION_UNKNOWN")
    effective={**previous, **update}
    if "rateLimitsByLimitId" in update:
        need(type(update["rateLimitsByLimitId"]) is dict,"PROVIDER_QUOTA_NOTIFICATION_UNKNOWN")
    elif root["limitId"]==c["bucket"]:
        effective.pop("rateLimitsByLimitId",None)
    else:
        known=previous.get("rateLimitsByLimitId")
        need(type(known) is dict and root["limitId"] in known,"PROVIDER_QUOTA_NOTIFICATION_UNKNOWN")
    return account_gate(c,a,effective)


class RPCError(RuntimeError):pass
class ProducerAuthorizationError(RPCError):pass

class ProviderRunFailure(RPCError):
    """A failure persisting/delivering a result must never deny a possible send."""
    def __init__(self,reason,*,sent,turn,terminal):
        super().__init__(reason)
        self.evidence={"provider_invoked":True if turn else None if sent else False,
                       "turn_start_sent_or_possible":sent,"terminal_observed":terminal,
                       "reconcile":True,"relaunch":False}



class RPC:
    def __init__(self,c,runtime,work):
        args=[c["binary"]]
        if c["mode"]=="fixture":args+=[c["fixture_script"]]
        else:
            # No API key/workload identity fallback, no new login or login token
            # copy. Preserve the host's ordinary configured policy.
            if any(k in os.environ for k in ("OPENAI_API_KEY","CODEX_ACCESS_TOKEN","GITHUB_TOKEN","GH_TOKEN","ANTHROPIC_API_KEY","OPENAI_IDENTITY_TOKEN_FILE")):
                raise ValueError("PROVIDER_HOST_CREDENTIAL_ENVIRONMENT_UNSAFE")
            args+=["-c",'forced_login_method="chatgpt"',"-c",'model_provider="openai"',
                   "-c","sqlite_home="+json.dumps(str(runtime/"sqlite")),
                   "-c","log_dir="+json.dumps(str(runtime/"logs")),
                   "app-server","--listen","stdio://"]
        for d in ("sqlite","logs"):(runtime/d).mkdir(mode=0o700,exist_ok=True)
        self.p=subprocess.Popen(args,cwd=work,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL,bufsize=0,start_new_session=True)
        self.q=queue.Queue(maxsize=512);self.pending=[];self.next_id=0;self.timeout=c["rpc_timeout_s"]
        self.reader=threading.Thread(target=self._read,daemon=True);self.reader.start()
    def _read(self):
        try:
            while True:
                b=self.p.stdout.readline(MAX_FRAME+1)
                if not b:break
                if len(b)>MAX_FRAME:raise RPCError("PROVIDER_FRAME_TOO_LARGE")
                try:o=strict_json(b)
                except (ValueError,TypeError,UnicodeError,RecursionError):raise RPCError("PROVIDER_NON_JSON_FRAME")
                if not isinstance(o,dict):raise RPCError("PROVIDER_NON_OBJECT_FRAME")
                self.q.put((o,b),timeout=2)
        except (OSError,RPCError,queue.Full,ValueError) as exc:
            try:self.q.put((None,str(exc).encode()),timeout=1)
            except queue.Full:pass
        finally:
            try:self.q.put((None,b"PROVIDER_TRANSPORT_CLOSED"),timeout=1)
            except queue.Full:pass
    def _put(self,o):
        if self.p.poll() is not None:raise RPCError("PROVIDER_PROCESS_NOT_RUNNING")
        raw=data(o)+b"\n"
        if len(raw)>MAX_FRAME:raise RPCError("PROVIDER_REQUEST_TOO_LARGE")
        # Pipe writes may be short; send only the remaining bytes, never
        # retransmit any prefix or the full turn/start request.
        view=memoryview(raw)
        while len(view):
            n=self.p.stdin.write(view)
            if not n:raise RPCError("PROVIDER_PIPE_WRITE_FAILED")
            view=view[n:]
        self.p.stdin.flush()
    def next(self,timeout):
        try:o,b=self.q.get(timeout=timeout)
        except queue.Empty:raise RPCError("PROVIDER_TIMEOUT")
        if o is None:raise RPCError("PROVIDER_TRANSPORT_UNAVAILABLE")
        if "method" in o and "id" in o:
            # Host never approves, answers interactive credentials, or runs
            # provider-requested external tools. Unknown delivery stays held.
            raise RPCError("PROVIDER_INTERACTIVE_REQUEST_UNSUPPORTED")
        return o,b
    def request(self,method,params):
        self.next_id+=1;i=self.next_id
        self._put({"method":method,"id":i,"params":params})
        end=time.monotonic()+self.timeout
        while time.monotonic()<end:
            o,b=self.next(max(.01,end-time.monotonic()))
            if o.get("id")==i and "method" not in o:
                if "error" in o:raise RPCError("PROVIDER_RPC_REJECTED")
                need(isinstance(o.get("result"),dict),"PROVIDER_RESULT_MISSING")
                return o["result"],b
            if "id" in o:raise RPCError("PROVIDER_UNMATCHED_RESPONSE")
            if len(self.pending)>=512:raise RPCError("PROVIDER_NOTIFICATION_OVERFLOW")
            self.pending.append((o,b))
        raise RPCError("PROVIDER_RPC_TIMEOUT")
    def initialise(self):
        self.request("initialize",{"clientInfo":{"name":"blender-workflow-provider","version":"1.0"}})
        self._put({"method":"initialized","params":{}})
    def gate(self,c):
        a,_=self.request("account/read",{"refreshToken":False})
        r,_=self.request("account/rateLimits/read",{})
        result=account_gate(c,a,r)
        if hasattr(self,"last_account"):
            need(self.last_account["account"]["planType"]==result["plan_type"]
                 and self.last_quota.get("accountId")==r.get("accountId"),"PROVIDER_ACCOUNT_CHANGED")
        self.last_account=a
        self.last_quota=r
        return self.check_pending_gate(c)
    def check_pending_gate(self,c):
        # Recheck every received notification conservatively. The official
        # rateLimits/updated payload is a RateLimitSnapshot, not an ordinary
        # usage authorization. It can only narrow the preceding account read.
        # Never use it to override a denial or fill unavailable entitlement.
        # Drain already queued frames before send as well as pending RPC frames.
        while True:
            try:o,b=self.q.get_nowait()
            except queue.Empty:break
            if o is None:raise RPCError("PROVIDER_TRANSPORT_UNAVAILABLE")
            if "id" in o:raise RPCError("PROVIDER_UNEXPECTED_PRETURN_FRAME")
            if len(self.pending)>=512:raise RPCError("PROVIDER_NOTIFICATION_OVERFLOW")
            self.pending.append((o,b))
        a=self.last_account;r=self.last_quota
        result=account_gate(c,a,r)
        for o,_ in self.pending:
            method=o.get("method")
            if method not in ("account/updated","account/rateLimits/updated"):
                need(not str(method).startswith("account/"),"PROVIDER_ACCOUNT_NOTIFICATION_UNKNOWN")
                continue
            p=o.get("params")
            need(isinstance(p,dict),"PROVIDER_ACCOUNT_NOTIFICATION_UNKNOWN")
            if method=="account/updated":
                need(p.get("authMode")=="chatgpt" and p.get("planType")==a["account"]["planType"],
                     "PROVIDER_ACCOUNT_CHANGED")
                # Auth-mode/plan metadata cannot establish an unchanged
                # personal identity. Treat any such event as ambiguous.
                raise ValueError("PROVIDER_ACCOUNT_CHANGED")
            result=quota_update(c,a,r,p)
        return result
    def event(self,timeout):
        if self.pending:return self.pending.pop(0)
        return self.next(timeout)
    def close(self):
        try:self.p.stdin.close()
        except OSError:pass
        try:self.p.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.p.terminate()
            try:self.p.wait(timeout=3)
            except subprocess.TimeoutExpired:self.p.kill();self.p.wait()
        try:self.p.stdout.close()
        except OSError:pass
        self.reader.join(timeout=1)


class Journal:
    def __init__(self,c,row,request,emit):
        self.root=private_dir(c["spool_root"]);self.folder=self.root/row["attempt"]
        self.row=row;self.emit=emit;self.obs=[];self.last=None;self.thread=None;self.turn=None;self.sent=False
        meta={"version":VERSION,"binding":row,"start_sha256":sha(data(request["verified_start"])),
              "prompt_sha256":request["prompt_sha256"],"manifest_sha256":request["manifest_sha256"],
              "role":c["role"],"model":c["model"],"mode":c["mode"],"authorized_at":request["authorized_at"],
              "host_isolation":"operator_attested_not_measured"}
        try:self.folder.mkdir(mode=0o700);fsync_dir(self.root)
        except FileExistsError:
            # Existence alone is an irreversible local no-resend barrier,
            # including a crash before writing the manifest.
            private_dir(self.folder)
            raise ValueError("PROVIDER_ATTEMPT_ALREADY_RECORDED_NO_RELAUNCH")
        self.meta=meta;immutable(self.folder/"attempt.json",data(meta)+b"\n")
        self.runtime=self.folder/"runtime";self.runtime.mkdir(mode=0o700)
        self.set("recorded")
    def set(self,state,**more):
        self.state={"version":VERSION,"binding":self.row,"state":state,"turn_start_sent_or_possible":self.sent,
                    "thread":self.thread,"turn":self.turn,"last_observation":self.last,
                    "at":stamp(),**more}
        atomic(self.folder/"state.json",self.state)
    def observe(self,state,raw,outcome=None,reason=None):
        n=len(self.obs)+1;at=stamp()
        evidence={"version":VERSION,"binding":self.row,"source":"codex_app_server_stdio",
                  "mode":self.meta["mode"],"ordinal":n,"observed_at":at,"state":state,
                  "thread":self.thread,"turn":self.turn,"outcome":outcome,"reason":reason,
                  "provider_frame_sha256":sha(raw),"provider_frame_b64":base64.b64encode(raw).decode()}
        b=data(evidence)+b"\n";h=sha(b)
        immutable(self.folder/("observation-%03d.json"%n),b)
        turn=self.turn if state in ("delivered","active","terminal") else None
        p=self.row|{"state":state,"turn":turn,"provider_evidence":h,
                    "provider_receipt":provider_receipt(self.row,state,turn,outcome,h),
                    "observed_at":at,"outcome":outcome}
        self.obs.append(p);self.last=p
        self.set(state)
        self.emit({"kind":"observation","provider_mode":self.meta["mode"],"observation":p,
                   "evidence_file":str(self.folder/("observation-%03d.json"%n))})
        return p
    def raw_final(self,raw,item):
        text=item.get("text")
        need(isinstance(text,str) and text and len(text.encode())<=MAX_FRAME,"PROVIDER_FINAL_MESSAGE_INVALID")
        atomic(self.folder/"final-message-envelope.json",{"binding":self.row,"thread":self.thread,"turn":self.turn,
                    "provider_frame_sha256":sha(raw),"provider_frame_b64":base64.b64encode(raw).decode(),
                    "text_sha256":sha(text.encode())})
        immutable(self.folder/"final-message.raw",text.encode())
        return text


def fail_payload(c,start,reason):
    p={"reason":reason}
    if c["role"]=="worker":p["grant"]=start["grant"]
    return p


def result_callback(row,obs,operation,payload):
    return row|{"turn":obs["turn"],"provider_receipt":obs["provider_receipt"],
                "operation":operation,"payload":payload}


def check_thread(c,result,work):
    thread=result.get("thread") or {};s=result.get("sandbox") or {}
    need(ident(thread.get("id")) and thread.get("ephemeral") is True
         and result.get("model")==c["model"] and result.get("modelProvider")=="openai"
         and result.get("cwd")==str(work) and result.get("approvalPolicy")=="on-request"
         and result.get("serviceTier") in (None,"default"),"PROVIDER_THREAD_POLICY_MISMATCH")
    t="workspaceWrite" if c["role"]=="worker" else "readOnly"
    need(s.get("type")==t and s.get("networkAccess",False) is False,"PROVIDER_SANDBOX_MISMATCH")
    if t=="workspaceWrite":
        need(all(Path(k).resolve()==work or work in Path(k).resolve().parents for k in s.get("writableRoots",[])),
             "PROVIDER_SANDBOX_WRITABLE_ROOTS")
    return thread["id"]


def run(c,request,prompt,emit,*,authorize=None):
    # Check the irreversible attempt barrier before a stale/mutated input
    # can obscure the fact that this exact authorization has been consumed.
    initial=binding_from_start(c,request["verified_start"])
    prior=private_dir(c["spool_root"])/initial["attempt"]
    if prior.exists() or prior.is_symlink():
        private_dir(prior)
        raise ValueError("PROVIDER_ATTEMPT_ALREADY_RECORDED_NO_RELAUNCH")
    row,work=verify_request(c,request,prompt)
    need(c["mode"]=="fixture" or callable(authorize),"PROVIDER_LIVE_PRODUCER_REQUIRED")
    if authorize is not None:authorize()
    j=Journal(c,row,request,emit);rpc=None;terminal=None;callback=None
    def finish(status,**more):
        j.set(status,**more)
        report={"kind":"result","provider_mode":c["mode"],"binding":row,"status":status,
                "thread":j.thread,"turn":j.turn,"observation":j.last,"callback":callback,
                "provider_invoked":True if j.turn else None if j.sent else False,
                "turn_start_sent_or_possible":j.sent,"terminal_observed":terminal is not None,
                "spool":str(j.folder),**more}
        atomic(j.folder/"result.json",report);emit(report);return report
    try:
        rpc=RPC(c,j.runtime,work);rpc.initialise()
        g=rpc.gate(c);atomic(j.folder/"preflight.json",g)
        sandbox="workspace-write" if c["role"]=="worker" else "read-only"
        x,_=rpc.request("thread/start",{"model":c["model"],"modelProvider":"openai","cwd":str(work),
                       "approvalPolicy":"on-request","sandbox":sandbox,"ephemeral":True,"serviceTier":"default"})
        j.thread=check_thread(c,x,work);j.set("thread_created")
        # Recheck the ordinary quota and same account immediately before send.
        g=rpc.gate(c);atomic(j.folder/"preflight-before-turn.json",g)
        # Recheck all source bytes and fresh producer authorization before the
        # one irreversible provider request. A crash after this marker is unknown.
        verify_request(c,request,prompt)
        if authorize is not None:
            try:authorize()
            except Exception:
                return finish("authorization_unconfirmed_no_send",reason="PROVIDER_CURRENT_INTENT_UNCONFIRMED")
        at=iso_time(request["authorized_at"])
        need(0<=(datetime.now(UTC)-at).total_seconds()<=c["launch_fresh_s"],"PROVIDER_LAUNCH_STALE")
        rpc.check_pending_gate(c)
        j.sent=True;j.set("turn_start_possible")
        # The durability barrier itself can take time. Recheck received
        # evidence again; we still know no provider request was written.
        try:rpc.check_pending_gate(c)
        except (ValueError,TypeError,KeyError,OSError,RPCError):
            j.sent=False
            raise
        policy={"type":"workspaceWrite","writableRoots":[str(work)],"networkAccess":False,
                "excludeSlashTmp":True,"excludeTmpdirEnvVar":True} if c["role"]=="worker" else {"type":"readOnly","networkAccess":False}
        x,b=rpc.request("turn/start",{"threadId":j.thread,"input":[{"type":"text","text":prompt.decode("utf-8")}],
            "cwd":str(work),"model":c["model"],"approvalPolicy":"on-request","sandboxPolicy":policy,
            "serviceTierForTurn":"default"})
        t=x.get("turn") or {};need(ident(t.get("id")) and t.get("status")=="inProgress","PROVIDER_TURN_ACK_INVALID")
        j.turn=t["id"];j.observe("delivered",b)
        end=time.monotonic()+c["turn_timeout_s"];started=False;finals=[]
        while time.monotonic()<end:
            o,raw=rpc.event(max(.01,end-time.monotonic()));method=o.get("method");p=o.get("params") or {}
            if method in ("turn/started","turn/completed","item/completed"):
                need(p.get("threadId")==j.thread,"PROVIDER_WRONG_THREAD")
            if method=="turn/started":
                turn=p.get("turn") or {}
                need(turn.get("id")==j.turn and turn.get("status")=="inProgress" and not started,"PROVIDER_WRONG_TURN")
                started=True;j.observe("active",raw)
            elif method=="item/completed":
                need(p.get("turnId")==j.turn,"PROVIDER_WRONG_TURN")
                item=p.get("item") or {}
                if item.get("type")=="agentMessage" and item.get("phase")=="final_answer":
                    finals.append((raw,item));need(len(finals)<=1,"PROVIDER_AMBIGUOUS_FINAL_MESSAGE")
            elif method=="turn/completed":
                turn=p.get("turn") or {}
                need(turn.get("id")==j.turn and turn.get("status") in OUTCOME,"PROVIDER_WRONG_TERMINAL")
                terminal=OUTCOME[turn["status"]]
                obs=j.observe("terminal",raw,terminal)
                if terminal!="completed":
                    callback=result_callback(row,obs,"fail",fail_payload(c,request["verified_start"],"Provider turn "+terminal))
                    return finish("terminal_failure",callback_source="provider_terminal_failure")
                if len(finals)!=1:
                    return finish("terminal_callback_missing",callback_source="none")
                text=j.raw_final(*finals[0])
                try:
                    val=strict_json(text)
                    need(isinstance(val,dict) and set(val)=={"operation","payload"} and val["operation"] in ("finish","fail")
                         and isinstance(val["payload"],dict) and not ({"job","thread"}&set(val["payload"])),"PROVIDER_FINAL_CALLBACK_INVALID")
                    if c["role"]=="worker":need(val["payload"].get("grant")==request["verified_start"]["grant"],"PROVIDER_FINAL_GRANT_MISMATCH")
                    proposed=result_callback(row,obs,val["operation"],val["payload"])
                    data(proposed)  # prove canonical serializability before retaining
                    callback=proposed
                except (ValueError,TypeError,KeyError,UnicodeError,RecursionError):
                    callback=None
                    return finish("terminal_callback_invalid",callback_source="raw_invalid")
                return finish("terminal_callback_ready",callback_source="raw_final_answer",
                              callback_raw_sha256=sha(text.encode()))
        raise RPCError("PROVIDER_TURN_TIMEOUT")
    except Exception as e:
        # Any failure after a possible send is uncertainty or a known terminal
        # with invalid/unavailable callback. Never falsely claim no invocation.
        # In particular do not retain a payload that failed serialization.
        callback=None
        reason=str(e) if re.fullmatch(r"[A-Z0-9_]+",str(e)) else type(e).__name__
        try:
            if not j.sent:
                obs=j.observe("not_delivered",data({"local":"no_turn_start_transmitted","reason":reason}),reason=reason)
                callback=result_callback(row,obs,"fail",fail_payload(c,request["verified_start"],"Provider preflight blocked: "+reason))
                return finish("not_delivered",callback_source="verified_local_no_send",reason=reason)
            if terminal is not None:return finish("terminal_callback_invalid",reason=reason,callback_source="none")
            if j.turn is None:j.observe("unknown",data({"local":"turn_start_possible_no_ack","reason":reason}),reason=reason)
            return finish("uncertain_no_relaunch",reason=reason,callback_source="none")
        except Exception:
            # Disk/emit failure may prevent result.json itself from being
            # written; the irreversible attempt directory still prohibits
            # resending. Expose only facts known in memory, not private bytes.
            raise ProviderRunFailure("PROVIDER_RESULT_UNCONFIRMED",sent=j.sent,turn=j.turn,
                      terminal=terminal is not None) from None
    finally:
        if rpc is not None:
            try:rpc.close()
            except Exception:pass  # cannot invalidate already journaled outcome


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("command",choices=("capabilities","preflight","run"))
    p.add_argument("--config");p.add_argument("--request");p.add_argument("--prompt");p.add_argument("--producer-config")
    p.add_argument("--enable-live-provider",action="store_true");p.add_argument("--fixture",action="store_true")
    a=p.parse_args()
    if a.command=="capabilities":
        print(data({"version":VERSION,"entry":"python -m launcher.codex_provider",
          "transport":"official codex app-server stdio JSON-RPC","live_connection":"requires_supported_host",
          "billing":"ChatGPT ordinary-only; same account, ordinaryUsageAllowed, zero credits, standard tier",
          "one_shot":True,"queue_writes":False,"automatic_approvals":False,
          "terminal":"exact raw final answer callback; ambiguity held"}).decode());return
    private_dir(Path(a.config).parent)
    c=config(read_json(a.config))
    need((c["mode"]=="fixture" and a.fixture and not a.enable_live_provider)
         or (c["mode"]=="app_server" and not a.fixture and (a.command=="preflight" or a.enable_live_provider)),
         "PROVIDER_EXPLICIT_MODE_REQUIRED")
    if a.command=="preflight":
        root=private_dir(c["spool_root"]);d=root/("preflight-"+str(time.monotonic_ns()));d.mkdir(mode=0o700)
        rpc=None
        try:
            rpc=RPC(c,d,private_dir(c["worker_root"]));rpc.initialise()
            g=rpc.gate(c);print(data({"kind":"preflight","provider_mode":c["mode"],"verified":True,"inference_started":False,**g}).decode())
        finally:
            if rpc is not None:rpc.close()
        return
    req_path=Path(a.request);prompt_path=Path(a.prompt)
    for pth in (req_path,prompt_path):
        parent=private_dir(pth.parent)
        worker=private_dir(c["worker_root"])
        need(parent!=worker and worker not in parent.parents,"PROVIDER_HOST_INPUT_NOT_WORKER_WRITABLE")
    req=read_json(req_path);prompt=private_read(prompt_path,MAX_PROMPT)
    emit=lambda v:print(data(v).decode(),flush=True)
    if c["mode"]=="fixture":
        run(c,req,prompt,emit)
    else:
        need(isinstance(a.producer_config,str),"PROVIDER_LIVE_PRODUCER_REQUIRED")
        pc=Path(a.producer_config);parent=private_dir(pc.parent);worker=private_dir(c["worker_root"])
        need(parent!=worker and worker not in parent.parents,"PROVIDER_HOST_INPUT_NOT_WORKER_WRITABLE")
        st=pc.lstat()
        need(pc.is_absolute() and pc.resolve()==pc and stat.S_ISREG(st.st_mode)
             and st.st_uid==os.geteuid() and st.st_nlink==1 and not st.st_mode&0o077,
             "PRIVATE_REGULAR_FILE_REQUIRED")
        from studio.producer_session import ProducerSession
        from .codex_provider_chain import run_chain
        session=ProducerSession(a.producer_config,live=True)
        result=run_chain(session,req["verified_start"],lambda _: (c,req,prompt),
                 {"durable_actors":[],"native_roles":[],"max_steps":0,"allow_review_pass":False},
                 max_jobs=1,emit=emit)
        emit(result)


if __name__=="__main__":
    try:main()
    except Exception as exc:
        code=str(exc) if re.fullmatch(r"[A-Z0-9_]+",str(exc)) else type(exc).__name__
        evidence=exc.evidence if isinstance(exc,ProviderRunFailure) else {
                  "provider_invoked":None,"turn_start_sent_or_possible":None,"reconcile":True,"relaunch":False}
        print(data({"kind":"error","error":code,**evidence}).decode());sys.exit(2)
