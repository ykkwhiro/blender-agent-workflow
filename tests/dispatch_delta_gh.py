"""Offline-only GitHub REST double with state CAS, immutable candidate refs and ancestry."""
import base64, fcntl,json,sys,uuid,hashlib
from pathlib import Path
from urllib.parse import unquote
root=Path(__file__).parent
cfg=json.loads((root/"config.json").read_text())
repo=cfg["repository"]; owner={"login":cfg["owner"]}
ref="refs/"+cfg["state_ref"]
assert sys.argv[1:4]==["api","--hostname","github.com"]
method, endpoint=sys.argv[5:7]; payload=json.load(sys.stdin) if method!="GET" else None
with (root/"lock").open("a") as lock:
    fcntl.flock(lock,fcntl.LOCK_EX)
    db=json.loads((root/"db").read_text())
    def reply(v,write=False):
        if write: (root/"db").write_text(json.dumps(db))
        print(json.dumps(v)); sys.exit(0)
    if endpoint=="user":
        if (root/"trace").exists():
            with (root/"trace").open("a") as trace:
                print(method, endpoint, file=trace)
        reply(owner)
    assert endpoint.startswith("repos/"+repo)
    path=endpoint[len("repos/"+repo):].lstrip("/")
    if (root/"trace").exists():
        from urllib.parse import parse_qs, urlsplit
        with (root/"trace").open("a") as trace:
            print(method, path or "repository", file=trace)
        def public(i):
            return {k:v for k,v in i.items() if k!="notes"}
        if path.startswith("issues?"):
            q=parse_qs(urlsplit(path).query)
            assert q["state"]==["open"] and q["per_page"]==["1"] and q["sort"]==["created"]
            wanted=set(q["labels"][0].split(","))
            rows=[public(i) for i in db["issues"].values() if i["state"]=="open"
                  and wanted<={x["name"] for x in i["labels"]}]
            reply(sorted(rows,key=lambda i:i["number"])[:1])
        if method=="GET" and path.startswith("issues/"):
            i=db["issues"][path.split("/")[1]]
            reply(i["notes"] if "/comments?" in path else public(i))
        if method=="PATCH" and path.startswith("issues/"):
            i=db["issues"][path.split("/")[1]]
            i["labels"]=[{"name":s} for s in payload["labels"]]
            i["state"]=payload.get("state",i["state"])
            reply(public(i),True)
    if method=="GET":
        if path=="": reply({"full_name":repo,"private":True,"permissions":{"push":True}})
        if path.startswith("branches/"):
            n=unquote(path.split("/",1)[1]); reply({"name":n,"commit":{"sha":db["refs"]["refs/heads/"+n]}})
        if path.startswith("compare/"):
            a,b=path[8:].split("?")[0].split("...")
            reply({"status":"ahead" if db["commits"][b]["parents"]==[a] else "diverged","merge_base_commit":{"sha":a}})
        if path.startswith("git/matching-refs/"):
            wanted="refs/"+path.split("git/matching-refs/",1)[1]
            reply([{"ref":wanted,"object":{"sha":db["refs"][wanted]}}] if wanted in db["refs"] else [])
        if path.startswith("git/commits/"):
            c=db["commits"][path.split("/")[-1]]; reply({"sha":path.split("/")[-1],"tree":{"sha":c["tree"]},"parents":[{"sha":p} for p in c["parents"]]})
        if path.startswith("contents/queue.json?ref="):
            c=db["commits"][path.split("=")[1]]; raw=db["trees"][c["tree"]]["tree"][0]["content"]
            reply({"content":base64.b64encode(raw.encode()).decode()})
        if path.startswith("issues?state=all&"): reply([{k:v for k,v in i.items() if k!="notes"} for i in db["issues"].values()])
        if path.startswith("issues/comments?"): reply([c for i in db["issues"].values() for c in i["notes"]])
        if path.startswith("issues/") and path.split("/")[-1].isdigit(): reply(db["issues"][path.split("/")[-1]])
    if method=="POST" and path in ("git/trees","git/commits"):
        k=hashlib.sha1((uuid.uuid4().hex+path).encode()).hexdigest()
        db["trees" if path=="git/trees" else "commits"][k]=payload
        # Offline fixture only: emulate an external owner edit during the
        # createCommit request, after producer's pre-CAS snapshot.
        sentinel=root/"edit-owner-during-commit"
        if path=="git/commits" and sentinel.exists():
            req=json.loads(sentinel.read_text());sentinel.unlink()
            for note in db["issues"][req["issue"]]["notes"]:
                if note["id"]==req["id"]:note["body"]+=" edited during CAS"
        move=root/"move-basis-during-commit"
        if path=="git/commits" and move.exists():
            req=json.loads(move.read_text());move.unlink()
            assert req["commit"] in db["commits"]
            db["refs"]["refs/heads/"+req["branch"]]=req["commit"]
        mutate=root/"mutate-model-during-commit"
        if path=="git/commits" and mutate.exists():
            mutate.unlink()
            with (root/"seed.blend").open("ab") as f:f.write(b"fixture-corruption")
        reply({"sha":k},True)
    if path=="git/refs" or path.startswith("git/refs/"):
        p=payload["sha"]
        if method=="POST":
            n=payload["ref"]; assert n not in db["refs"]
        else:
            n="refs/"+path[len("git/refs/"):]; assert payload["force"] is False
            assert db["commits"][p]["parents"]==[db["refs"][n]]
        db["refs"][n]=p;reply({"object":{"sha":p}},True)
    if path=="issues" and method=="POST":
        if (root/"fail-before-issue").exists():
            (root/"fail-before-issue").unlink();sys.exit(1)
        n=str(max(map(int,db["issues"]),default=0)+1)
        row={"number":int(n),"title":payload["title"],"body":payload["body"],"state":"open",
             "locked":False,"assignees":[],"labels":[{"name":s} for s in payload.get("labels",[])],"comments":0,"notes":[],"user":owner}
        db["issues"][n]=row
        if (root/"lose-issue-ack").exists():
            (root/"lose-issue-ack").unlink();(root/"db").write_text(json.dumps(db));sys.exit(1)
        reply(row,True)
    if path.startswith("issues/") and path.endswith("/comments") and method=="POST":
        if (root/"fail-before-comment").exists():
            (root/"fail-before-comment").unlink();sys.exit(1)
        n=path.split("/")[1];i=db["issues"][n];i["comments"]+=1
        c={"id":int(n)*1000000+i["comments"],"user":owner,"issue_url":"issues/"+n,"body":payload["body"]}
        i["notes"].append(c);reply(c,True)
raise AssertionError((method,endpoint))
