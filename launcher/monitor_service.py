"""Run one read-only monitoring cycle or periodic polling. No corrective writes.

Runtime and state files are local, project-specific, trusted inputs. Emits
structured notifications and diagnosis requests; never launches an LLM.
"""
import argparse,json,os,sys,subprocess,tempfile,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def atomic_json(path,value):
    p=Path(path)
    if not p.is_absolute() or not p.parent.is_dir() or p.parent.resolve()!=p.parent or p.is_symlink():
        raise ValueError("SAFE_ABSOLUTE_LOCAL_FILE_REQUIRED")
    fd,temp=tempfile.mkstemp(prefix=".monitor-",dir=p.parent)
    try:
        os.fchmod(fd,0o600)
        with os.fdopen(fd,"w") as f:
            json.dump(value,f,ensure_ascii=False,separators=(",",":"));f.flush();os.fsync(f.fileno())
        os.replace(temp,p)
    finally:
        if os.path.exists(temp):os.unlink(temp)

def read_optional(path):
    if path is None:return None
    p=Path(path)
    if not p.exists():return None
    if p.is_symlink() or not p.is_file():raise ValueError("TRUSTED_LOCAL_FILE_REQUIRED")
    return json.loads(p.read_text())

def cycle(config,state_path,runtime_path=None,expect_runtime=False,thresholds=None,runner=subprocess.run,snapshot=None):
    c=Path(config).resolve(strict=True);s=Path(state_path)
    if not s.is_absolute() or s==c or (runtime_path and s==Path(runtime_path)):raise ValueError("SEPARATE_MONITOR_STATE_REQUIRED")
    previous=read_optional(s)
    try:runtime=read_optional(runtime_path)
    except (OSError,ValueError,json.JSONDecodeError):runtime=None
    payload={"previous":previous,"runtime":runtime,"expect_runtime":expect_runtime,"thresholds":thresholds or {}}
    args=[sys.executable,"-m","studio.monitor","--config",str(c)]
    if snapshot is None:args+=["--github-read"]
    else:payload["snapshot"]=snapshot
    out=runner(args,cwd=ROOT,input=json.dumps(payload),text=True,capture_output=True,timeout=300)
    result=json.loads(out.stdout)
    if out.returncode or not result.get("read_only") or "state" not in result:
        raise ValueError("MONITOR_UNCERTAIN")
    atomic_json(s,result["state"])
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--config",required=True);p.add_argument("--state",required=True);p.add_argument("--runtime")
    p.add_argument("--expect-runtime",action="store_true");p.add_argument("--thresholds");p.add_argument("--interval",type=float,default=0)
    a=p.parse_args();limits=read_optional(a.thresholds) if a.thresholds else None
    if a.interval and a.interval<5:raise ValueError("POLL_INTERVAL_AT_LEAST_5_SECONDS")
    while True:
        result=cycle(a.config,a.state,a.runtime,a.expect_runtime,limits)
        # Every report has metrics; notifications/diagnose are transition-only.
        print(json.dumps(result,ensure_ascii=False,separators=(",",":")),flush=True)
        if not a.interval:break
        time.sleep(a.interval)

if __name__=="__main__":
    try:main()
    except (ValueError,OSError,subprocess.SubprocessError,json.JSONDecodeError) as e:
        print(json.dumps({"error":str(e)[:200],"read_only":True,"mutates_board":False}),file=sys.stderr);sys.exit(2)
