"""Durable quality preparation: trusted local capture outside the state writer."""
import json, os, re, stat, tempfile
from pathlib import Path
from .api import data, need, sha, unique
from .basis import ModelBasis
from .quality import check

MAX_RECEIPT_BYTES=60000

def receipt_path(project,job):
    need(type(job) is str and re.fullmatch(r"[0-9a-f]{32}",job),"QUALITY_JOB")
    root=ModelBasis(project).root
    folder=root/"review-evidence"/job
    need(folder.is_dir() and folder.resolve()==folder,"QUALITY_CAPTURE_NOT_READY")
    return folder/"completed-receipt.json"

def publish(project,receipt):
    """Only trusted capture process calls this; file path is never supplied by actors."""
    p=receipt_path(project,receipt["job"])
    raw=data(receipt);need(len(raw)<=MAX_RECEIPT_BYTES,"QUALITY_RECEIPT_TOO_LARGE")
    fd,tmp=tempfile.mkstemp(prefix=".receipt-",dir=p.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(raw);f.flush();os.fsync(f.fileno())
        # Link once, not overwrite. A competing capture cannot replace a completed receipt.
        os.link(tmp,p,follow_symlinks=False)
        dfd=os.open(p.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(dfd)
        finally:os.close(dfd)
    finally:
        os.unlink(tmp)
    return sha(raw)

def load(project,job,base,candidate):
    p=receipt_path(project,job)
    need(p.is_file() and p.resolve()==p,"QUALITY_CAPTURE_NOT_READY")
    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        st=os.fstat(f.fileno());need(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid() and not(st.st_mode&0o022)
                                    and 0<st.st_size<=MAX_RECEIPT_BYTES,"QUALITY_RECEIPT_FILE")
        raw=f.read(MAX_RECEIPT_BYTES+1)
        after=p.stat(follow_symlinks=False)
        need(os.path.samestat(st,after) and st.st_ctime_ns==after.st_ctime_ns,"QUALITY_RECEIPT_CHANGED")
    rec=json.loads(raw,object_pairs_hook=unique)
    need(data(rec)==raw,"QUALITY_RECEIPT_NONCANONICAL")
    check(project,rec,base,candidate,job)
    return rec
