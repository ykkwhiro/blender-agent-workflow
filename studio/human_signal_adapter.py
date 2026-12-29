"""Private trusted host receipt adapter for human notification policy.

Do not populate this directory from Issue text, worker output, or arbitrary
stdin. The host must independently verify the source and authorize the
human-facing decision/evidence before writing these receipts.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from .api import data, sha, unique, need

SOURCE_KINDS={
    "operator_decision": {"decision_required","missing_requirement","deadline"},
    "verified_execution_host": {"permission_block","quota_block","safety_block"},
    "independent_quality_review": {"confirmed_regression","milestone","safety_block"},
}
HEX=re.compile("[0-9a-f]{64}\\Z")


def private_dir(path):
    p=Path(path).absolute()
    st=p.lstat()
    need(p.resolve()==p and stat.S_ISDIR(st.st_mode) and st.st_uid==os.geteuid()
         and not st.st_mode&0o022,"PRIVATE_OWNED_DIRECTORY_REQUIRED")
    return p


def safe_regular(path):
    st=path.lstat()
    need(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid()
         and not st.st_mode&0o077 and st.st_nlink==1,"PRIVATE_OWNED_REGULAR_FILE_REQUIRED")
    return st


def read_private(path, limit=2_000_000):
    before=safe_regular(path)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        need(os.path.samestat(before,st) and st.st_size<=limit,"PRIVATE_RECEIPT_CHANGED_OR_TOO_LARGE")
        raw=f.read(limit+1)
        after=path.lstat()
        need(len(raw)<=limit and os.path.samestat(st,after) and st.st_ctime_ns==after.st_ctime_ns,
             "PRIVATE_RECEIPT_CHANGED_OR_TOO_LARGE")
    return raw


def read_envelope(folder):
    """Trusted operator-owned directory, never raw issue/LLM records.

    index.json names exact evidence files by content digest. Each receipt
    contains the host-reviewed typed observation, including the original
    evidence location/digest and authorized reason/action. No freeform signal
    from the index is interpreted. Receipt authority is trust in the host
    that alone can write this directory, not the 'verified' boolean.
    """
    if folder is None:return None
    folder=private_dir(folder)
    raw=read_private(folder/"index.json")
    idx=json.loads(raw,object_pairs_hook=unique)
    need(isinstance(idx,dict) and idx.get("version")==1
         and set(idx)=={"version","project","state_ref","seq","observed_at","receipts"}
         and isinstance(idx["receipts"],list),"HOST_SIGNAL_INDEX")
    records=[];seen=set()
    for h in idx["receipts"]:
        need(isinstance(h,str) and HEX.fullmatch(h) and h not in seen,"HOST_SIGNAL_DIGEST")
        seen.add(h)
        receipt_raw=read_private(folder/(h+".json"))
        need(sha(receipt_raw)==h,"HOST_SIGNAL_RECEIPT_HASH")
        receipt=json.loads(receipt_raw,object_pairs_hook=unique)
        need(isinstance(receipt,dict) and receipt.get("version")==1
             and all(receipt.get(k)==idx[k] for k in ("project","state_ref","seq","observed_at"))
             and receipt.get("authorized_for_human_notification") is True,"HOST_SIGNAL_RECEIPT_BINDING")
        s=receipt.get("observation")
        need(isinstance(s,dict) and s.get("kind") in SOURCE_KINDS.get(receipt.get("source"),set()),
             "HOST_SIGNAL_SOURCE_NOT_AUTHORIZED")
        evidence=receipt.get("evidence")
        need(isinstance(evidence,dict) and isinstance(evidence.get("source_sha256"),str)
             and HEX.fullmatch(evidence["source_sha256"]) and evidence["source_sha256"]!="0"*64,
             "HOST_SIGNAL_SOURCE_EVIDENCE_REQUIRED")
        # Source bytes are independently acquired by the trusted host; hash
        # verification here prevents replacing those bytes after authorization.
        source_raw=read_private(folder/(evidence["source_sha256"]+".evidence"))
        need(sha(source_raw)==evidence["source_sha256"],"HOST_SIGNAL_SOURCE_EVIDENCE_HASH")
        need(isinstance(evidence.get("location"),str) and 0<len(evidence["location"])<=500
             and isinstance(evidence.get("excerpt"),str) and 0<len(evidence["excerpt"])<=1000,
             "HOST_SIGNAL_EVIDENCE_LOCATION_EXCERPT")
        excerpt=evidence["excerpt"].encode()
        need(excerpt in source_raw,"HOST_SIGNAL_EXCERPT_NOT_IN_SOURCE")
        need(s.get("status") in ("active","resolved"),"HOST_SIGNAL_STATUS")
        # Never take source, evidence or verified from observation itself.
        rec={k:s[k] for k in ("kind","subject","event","status","reason","human_action",
                              "deadline","basis","significant","comparison") if k in s}
        if s.get("kind")=="milestone" and s.get("comparison") is not None:
            cmp=s["comparison"]
            need(isinstance(cmp,dict) and isinstance(cmp.get("sha256"),str)
                 and HEX.fullmatch(cmp["sha256"]),"HOST_SIGNAL_COMPARISON_INVALID")
            need(sha(read_private(folder/(cmp["sha256"]+".comparison"),limit=100_000_000))==cmp["sha256"],
                 "HOST_SIGNAL_COMPARISON_HASH")
        rec.update(source=receipt["source"],verified=True,evidence={
            "receipt_sha256":h,
            "source_sha256":evidence["source_sha256"],"location":evidence["location"],
            "excerpt":evidence["excerpt"],
            **({"quality_receipt_sha256":evidence["quality_receipt_sha256"]}
               if "quality_receipt_sha256" in evidence else {})})
        records.append(rec)
    return {k:idx[k] for k in ("project","state_ref","seq","observed_at")} | {"records":records}
