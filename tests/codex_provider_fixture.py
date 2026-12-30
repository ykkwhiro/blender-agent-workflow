"""Synthetic official app-server JSON-RPC wire fixture. Never calls a model."""
import json,sys
from pathlib import Path
cwd=Path.cwd();scenario=json.loads((cwd/"scenario.json").read_text()) if (cwd/"scenario.json").is_file() else {}
mode=scenario.get("mode","success")
thread="fixture-thread-"+scenario.get("tag","one")
turn="fixture-turn-"+scenario.get("tag","one")

def send(o):print(json.dumps(o,separators=(",",":")),flush=True)
def response(i,r):send({"id":i,"result":r})
def event(method,params):send({"method":method,"params":params})

reads=0
for line in sys.stdin:
    m=json.loads(line);method=m.get("method");i=m.get("id");p=m.get("params",{})
    if method=="initialize":
        if mode=="init_fail":sys.exit(4)
        response(i,{"userAgent":"fixture","platformFamily":"fixture","platformOs":"fixture"})
    elif method=="initialized":continue
    elif method=="account/read":
        response(i,{"requiresOpenaiAuth":True,"account":{"type":"apiKey" if mode=="api_key" else "chatgpt",
            "email":"wrong@example.invalid" if mode=="account_mismatch" else "fixture@example.invalid","planType":"prolite"}})
    elif method=="account/rateLimits/read":
        reads+=1
        if reads==2 and mode.startswith("notify_"):
            v={"limitId":"codex","planType":"prolite","primary":{"usedPercent":20},"secondary":None,
               "credits":{"hasCredits":False,"unlimited":False,"balance":"0"},"rateLimitReachedType":None}
            p2={"rateLimits":v}
            if mode=="notify_credits":v["credits"].update(hasCredits=True,balance="1")
            if mode=="notify_quota":v["primary"]["usedPercent"]=99
            if mode=="notify_reached":v["rateLimitReachedType"]="primary"
            if mode=="notify_spend":v["spendControlReached"]=True
            if mode=="notify_unknown":v["credits"]=None
            if mode=="notify_unknown_bucket":v["limitId"]="unrecognized"
            if mode=="notify_missing":p2={}
            if mode=="notify_revoked":p2["ordinaryUsageAllowed"]=False
            event("account/rateLimits/updated",p2)
        result={"accountId":"fixture-account","ordinaryUsageAllowed":None if mode=="quota_unknown" else mode!="quota_block",
            "rateLimits":{"limitId":"codex","planType":"prolite","primary":{"usedPercent":99 if mode=="quota_high" else 20},
                          "secondary":None,"credits":None if mode=="credits_unknown" else {"hasCredits":mode=="credits","unlimited":False,"balance":"1" if mode=="credits" else "0"},
                          "rateLimitReachedType":None}}
        if mode.startswith("dual_"):
            safe=json.loads(json.dumps(result["rateLimits"]))
            result["rateLimitsByLimitId"]={"codex":safe}
            root=result["rateLimits"]
            if mode=="dual_root_credits":root["credits"].update(hasCredits=True,balance="1")
            if mode=="dual_root_high":root["primary"]["usedPercent"]=100
            if mode=="dual_root_reached":root["rateLimitReachedType"]="primary"
            if mode=="dual_root_unknown":root["credits"]=None
            if mode=="dual_root_distinct":root["limitId"]="other";root["credits"].update(hasCredits=True,balance="1")
            if mode=="dual_root_id_unknown":root["limitId"]=None
            if mode=="dual_both_safe_conflict":root["primary"]["usedPercent"]=21
            if mode=="dual_map_bad":safe["credits"].update(hasCredits=True,balance="1")
        response(i,result)
    elif method=="thread/start":
        s={"type":"workspaceWrite" if p["sandbox"]=="workspace-write" else "readOnly","networkAccess":False}
        if s["type"]=="workspaceWrite":s["writableRoots"]=[p["cwd"]]
        if mode=="sandbox_wrong":s={"type":"dangerFullAccess"}
        response(i,{"thread":{"id":thread,"ephemeral":True},"model":p["model"],"modelProvider":"openai",
            "cwd":p["cwd"],"approvalPolicy":"on-request","sandbox":s,"serviceTier":"default"})
    elif method=="turn/start":
        f=cwd/"fixture-turn-count";f.write_text(str(int(f.read_text())+1 if f.exists() else 1))
        assert p["threadId"]==thread and p["serviceTierForTurn"]=="default"
        assert p["sandboxPolicy"]["networkAccess"] is False and p["approvalPolicy"]=="on-request"
        if mode=="no_ack":sys.exit(3)
        # A real connection may deliver started before the RPC ack.
        event("turn/started",{"threadId":thread,"turn":{"id":turn,"status":"inProgress","items":[]}})
        response(i,{"turn":{"id":turn,"status":"inProgress","items":[]}})
        if mode=="wrong_turn":event("turn/completed",{"threadId":thread,"turn":{"id":"wrong-turn","status":"completed","items":[]}});continue
        if mode=="interactive":
            send({"method":"item/commandExecution/requestApproval","id":999,"params":{"threadId":thread,"turnId":turn}})
            continue
        if mode=="failed":event("turn/completed",{"threadId":thread,"turn":{"id":turn,"status":"failed","items":[]}});continue
        if mode=="cancelled":event("turn/completed",{"threadId":thread,"turn":{"id":turn,"status":"interrupted","items":[]}});continue
        text=scenario.get("final_text",json.dumps({"operation":"finish","payload":{"verdict":"different","reason":"fixture"}}))
        if mode!="missing_final":
            event("item/completed",{"threadId":thread,"turnId":turn,"item":{"type":"agentMessage","id":"item-final",
                       "phase":"final_answer" if mode!="commentary_only" else "commentary","text":text}})
        if mode=="duplicate_final":
            event("item/completed",{"threadId":thread,"turnId":turn,"item":{"type":"agentMessage","id":"item-final-2",
                       "phase":"final_answer","text":text}})
        event("turn/completed",{"threadId":thread,"turn":{"id":turn,"status":"completed","items":[]}})
    else:raise SystemExit("unexpected RPC method")
