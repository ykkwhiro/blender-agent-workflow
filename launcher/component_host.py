"""System-side process orchestration; explicit trusted role launcher adapter.

Each role command reads one JSON job payload from stdin and returns one JSON
callback payload on stdout. It can bridge to an authorized isolated model
environment but must not make independent state mutations. No default LLM
provider, credentials, or paid API. The host owns claims and receipt callbacks.
"""
import argparse,json,os,shutil,subprocess,sys,tempfile,time,secrets
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from launcher.monitor_adapter import local_host_inventory
from launcher.monitor_service import atomic_json
from studio.project import load
from studio.work_routes import local_actor
def need(x,msg):
    if not x:raise ValueError(msg)
def role_commands(path,project=None):
    cfg=json.loads(Path(path).read_text())
    need(set(cfg)==set(project.roles if project else ("research","worker","review")),"ROLE_COMMANDS_REQUIRED")
    for role,argv in cfg.items():
        need(type(argv)==list and argv and all(type(x)==str and x for x in argv)
             and shutil.which(argv[0]),"INVALID_ROLE_COMMAND "+role)
    return cfg

class Host:
    def __init__(self,config,commands,runtime_out=None,coverage="partial",spool=None):
        self.config=str(Path(config).resolve())
        self.commands=commands;self.jobs={};self.capture_jobs={};self.runtime_out=runtime_out
        self.coverage=coverage;self.project=load(self.config)
        self.spool=Path(spool or Path(self.project.model["root"])/"role-spool")
        need(not runtime_out or Path(runtime_out).is_absolute() and Path(runtime_out)!=Path(self.config),"RUNTIME_OUT_PATH")
    def observe(self,mode="normal",reason=None):
        if self.runtime_out:
            atomic_json(self.runtime_out,local_host_inventory(self,self.project,coverage=self.coverage,mode=mode,mode_reason=reason))
    def dispatch(self,action,payload=None):
        args=[sys.executable,"-m","studio.dispatch",action,"--config",self.config]
        if action in ("queue","tick","start","resume","quality-ready"):
            args.append("--local-host")
        if action not in ("queue","check","capabilities"):args+=["--live"]
        res=subprocess.run(args,cwd=ROOT,input=json.dumps(payload or {}),text=True,capture_output=True,timeout=300)
        out=json.loads(res.stdout)
        # Any uncertainty/CAS/receipt error stops this host. Never launch from
        # an unconfirmed claim or retry an uncertain mutation automatically.
        need(res.returncode==0 and "error" not in out,"DISPATCH_UNCERTAIN "+str(out))
        return out
    def launch_quality(self,claim):
        job=claim["job"];key=job["job"]
        need(claim.get("quality_render") is True and claim.get("launch") is False
             and job["role"]=="review" and job.get("quality_pending") is True and key not in self.capture_jobs,
             "QUALITY_CLAIM_NOT_CONFIRMED")
        self.spool.mkdir(mode=0o700,parents=True,exist_ok=True)
        need(self.spool.resolve()==self.spool,"SPOOL_PATH")
        folder=self.spool/(key+"-quality");folder.mkdir(mode=0o700)
        atomic_json(folder/"input.json",{"job":key,"quality_pending":True})
        log=open(folder/"result.json","w+");err=open(folder/"stderr.txt","w+")
        try:
            args=[sys.executable,"-m","studio.dispatch","quality-render","--config",self.config,"--live","--local-host"]
            proc=subprocess.Popen(args,cwd=ROOT,stdin=subprocess.PIPE,stdout=log,stderr=err,text=True)
            proc.stdin.write(json.dumps({"job":key}));proc.stdin.close()
            self.capture_jobs[key]={"process":proc,"log":log,"err":err,"folder":folder}
        except BaseException:
            log.close();err.close()
            # Preserve private spool and pending receipt; no automatic release.
            raise
    def reap_quality(self):
        for key,row in list(self.capture_jobs.items()):
            if row["process"].poll() is None:continue
            confirmed=False
            try:
                row["log"].seek(0);result=json.load(row["log"])
                need(row["process"].returncode==0 and result.get("captured") is True
                     and result.get("job_id")==key and result.get("launch") is False,"QUALITY_CAPTURE_UNCERTAIN")
                ready=self.dispatch("quality-ready",{"job":key})
                need(ready.get("launch") is True and ready.get("job_id")==key,"QUALITY_READY_UNCONFIRMED")
                confirmed=True;del self.capture_jobs[key]
                self.launch(ready)
            finally:
                row["log"].close();row["err"].close()
                if confirmed:shutil.rmtree(row["folder"])

    def claim_actor(self, claim):
        project = load(self.config)
        need(project.identity == self.project.identity, "LOCAL_PROJECT_CHANGED")
        if "local_host_actors_v1" not in project.cfg and "local_host_actors_v1" not in self.project.cfg:
            # Legacy direct callers only. A rosterless --local-host tick cannot
            # claim, and --local-host start cannot bind a generated name.
            return "host-"+secrets.token_hex(12)
        route = claim.get("work_assignment")
        actor = route.get("actor") if type(route) is dict else None
        registry = project.cfg.get("work_routes_v1")
        entry = registry.get(actor) if type(registry) is dict and type(actor) is str else None
        need(claim.get("job_id") == claim["job"]["job"] and claim.get("launch") is True
             and claim.get("run") is False and type(entry) is dict and route == dict(entry, actor=actor)
             and entry.get("project") == project.identity and entry.get("enabled") is True
             and entry.get("role") == claim["job"]["role"] and entry.get("thread") == actor
             and entry.get("mode") == "native" and local_actor(project, route),
             "LOCAL_ASSIGNMENT_MISMATCH")
        return actor

    def launch(self,claim,continuation=None):
        job=claim["job"];key=job["job"];role=job["role"]
        actor=continuation["thread"] if continuation is not None else self.claim_actor(claim)
        if continuation is None:
            started=self.dispatch("start",{"job":key,"thread":actor})
            need(started.get("run") is True,"START_NOT_CONFIRMED")
            job=started["job"];grant=started.get("grant")
            if job.get("planning"):
                need(job["job"]==key and job["role"]=="worker" and grant is None and job.get("allow_edit") is False
                     and job.get("scope")==[] and job.get("branch") is None,"PLANNING_START_NOT_CONFIRMED")
        else:
            grant=continuation["grant"]
            job=job|{"scope":continuation["scope"]}
        # No provider process exists before durable start. Each confirmed attempt
        # has a private, durable spool; uncertain callback never removes it.
        folder=None;log=None;err=None;proc=None
        try:
            self.spool.mkdir(mode=0o700,parents=True,exist_ok=True)
            need(self.spool.resolve()==self.spool,"SPOOL_PATH")
            folder=self.spool/(key+"-"+secrets.token_hex(8));folder.mkdir(mode=0o700)
            payload={"job":job,"thread":actor,"grant":grant,"config":self.config}
            atomic_json(folder/"input.json",payload)
            log=open(folder/"result.json","w+");err=open(folder/"stderr.txt","w+")
            proc=subprocess.Popen(self.commands[role],cwd=ROOT,stdin=subprocess.PIPE,stdout=log,stderr=err,text=True)
            proc.stdin.write(json.dumps(payload));proc.stdin.close()
            self.jobs[key]={"process":proc,"log":log,"err":err,"folder":folder,
                            "grant":grant,"thread":actor,"job":job}
        except BaseException:
            if proc is not None and proc.poll() is None:
                proc.terminate();proc.wait(timeout=20)
            if log:log.close()
            if err:err.close()
            cb={"job":key,"thread":actor,"reason":"role launch or private spool failed after confirmed start"}
            if grant:cb["grant"]=grant
            # Failure itself must be durable; where uncertain preserve any existing
            # spool and halt. If disk is unavailable, queue and runtime pause are
            # the reconciliation evidence, not an invented actor heartbeat.
            self.dispatch("fail",cb)
            if folder and folder.exists():shutil.rmtree(folder)
            raise
    def reap(self):
        for key,row in list(self.jobs.items()):
            proc=row["process"]
            if proc.poll() is None:continue
            # Publish the actual terminal process before awaiting its durable callback.
            # This lets the monitor distinguish missing callback from missing execution.
            self.observe()
            callback={"job":key,"thread":row["thread"]}
            if row["grant"]: callback["grant"]=row["grant"]
            confirmed=False
            try:
                row["log"].flush();row["err"].flush()
                if proc.returncode!=0:
                    self.dispatch("fail",callback|{"reason":"role process failed (private runner log)"})
                    confirmed=True;del self.jobs[key];self.observe()
                    continue
                row["log"].seek(0)
                payload=json.load(row["log"])
                need(type(payload)==dict,"ROLE_OUTPUT")
                # A worker may request a scope extension, then receives a new
                # grant only after the trusted dispatcher durably confirms it.
                if row["job"].get("planning"):
                    need(row["job"]["role"]=="worker" and not row["grant"] and not row["job"]["allow_edit"],"PLANNING_ROLE")
                    pinned={k:row["job"][k] for k in ("expected_seq","basis","comparison")}
                    if set(payload)=={"prepare"}:
                        plan=payload["prepare"]
                        need(type(plan) is dict and not (set(plan)&(set(callback)|set(pinned))),"ROLE_OUTPUT_IDENTITY")
                        prepared=self.dispatch("prepare-worker",plan|callback|pinned)
                        need(prepared.get("job_id")==key and prepared.get("launch") is False and prepared.get("run") is False,
                             "PLANNING_NOT_CONFIRMED")
                        if prepared.get("edit_ready") is True:
                            j=prepared.get("job")
                            need(isinstance(prepared.get("grant"),str) and bool(prepared["grant"])
                                 and type(j) is dict and j.get("job")==key and j.get("role")=="worker"
                                 and not j.get("planning") and j.get("allow_edit") is True
                                 and bool(j.get("scope")) and j["scope"]==prepared.get("scope")
                                 and prepared.get("state")=="running","RESERVATION_NOT_CONFIRMED")
                            # Only discard planning evidence once the reservation
                            # response itself (not just its transport) is confirmed.
                            del self.jobs[key];confirmed=True
                            self.launch({"job":j},row|prepared)
                        else:
                            need(prepared.get("poll") is True and prepared.get("released") is True
                                 and not prepared.get("grant") and prepared.get("state") in ("ready","screened","discovered"),
                                 "PLANNING_NOT_CONFIRMED")
                            del self.jobs[key];confirmed=True
                    else:
                        need(set(payload)=={"verdict","reason"},"PLANNING_OUTPUT")
                        done=self.dispatch("finish",payload|callback|pinned)
                        need(done.get("job_id")==key and done.get("poll") is True and done.get("released") is True
                             and done.get("run") is False and done.get("launch") is False and not done.get("grant")
                             and done.get("state") in ("research_wait","held","screened","discovered"),"PLANNING_NOT_CONFIRMED")
                        del self.jobs[key];confirmed=True
                elif set(payload)=={"extend"}:
                    need(row["job"]["role"]=="worker","EXTEND_ROLE")
                    try:
                        if row["job"].get("dynamic_plan"):
                            need(type(payload["extend"]) is dict,"DYNAMIC_VERTEX_REQUEST_REQUIRED")
                            request={"vertex_request":payload["extend"]}
                        elif type(payload["extend"]) is dict:
                            need(row["job"].get("requested_types") and set(payload["extend"])=={"scope","operation_types"},"EXTEND_OPERATION_TYPES_FIELDS")
                            request=payload["extend"]
                        else:request={"scope":payload["extend"]}
                        extended=self.dispatch("extend",callback|request)
                    except ValueError as ex:
                        # Dispatch errors are ambiguous in general; do not call
                        # fail/release on a potentially changed grant.
                        raise ValueError("EXTENSION_NOT_CONFIRMED; inspect queue") from ex
                    del self.jobs[key]
                    confirmed=True
                    self.launch({"job":extended.get("job",row["job"]|{"scope":extended["scope"]})},row|extended)
                else:
                    need(not (set(payload)&set(callback)),"ROLE_OUTPUT_IDENTITY")
                    self.dispatch("finish",payload|callback)
                    confirmed=True;del self.jobs[key]
                self.observe()
            except BaseException:
                self.observe("paused","uncertain callback or extension; reconcile durable receipt")
                raise
            finally:
                row["log"].close();row["err"].close()
                if confirmed:
                    if isinstance(row["folder"],Path):shutil.rmtree(row["folder"])
                    else:row["folder"].cleanup()
    def run(self,once=False,poll=2.0,idle_poll=30.0):
        need(not self.spool.exists() or not any(self.spool.iterdir()),"UNRECONCILED_PRIVATE_SPOOL")
        while True:
            self.observe()
            self.reap_quality()
            self.reap()
            result=self.dispatch("tick")
            if result.get("quality_render") is True:
                self.launch_quality(result);self.observe();continue
            if result.get("launch") is True:
                self.launch(result);self.observe();continue
            need(result.get("status") not in ("needs_repair","migration_required"),"DISPATCH_NOT_READY")
            if result.get("poll"):continue
            if once and not self.jobs and not self.capture_jobs:return
            time.sleep(poll if self.jobs or self.capture_jobs else idle_poll)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config",required=True);p.add_argument("--roles",required=True)
    p.add_argument("--validate-only",action="store_true");p.add_argument("--once",action="store_true")
    p.add_argument("--runtime-out",help="absolute private runtime observation JSON path")
    p.add_argument("--runtime-coverage",choices=["partial","complete"],default="partial",
                   help="complete only when this host is proven the project's sole execution host")
    p.add_argument("--spool",help="private durable callback spool")
    p.add_argument("--idle-poll",type=float,default=30.0)
    a=p.parse_args()
    commands=role_commands(a.roles,load(a.config))
    if a.validate_only:
        print(json.dumps({"valid":True,"roles":sorted(commands),"launch":False}));return
    host=Host(a.config,commands,a.runtime_out,a.runtime_coverage,a.spool)
    try:host.run(a.once,idle_poll=a.idle_poll)
    except BaseException:
        host.observe("paused","host halted; reconcile actual execution and queue")
        raise
if __name__=="__main__":
    try: main()
    except (ValueError,OSError,KeyError,subprocess.TimeoutExpired,json.JSONDecodeError) as e:
        print(json.dumps({"error":str(e),"launch":False}),file=sys.stderr);sys.exit(2)
