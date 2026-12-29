"""Local, private operator CLI. No remote execution or credential handling."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

from . import controller, evidence
from .api import data, jsonfile, need, sha, unique

ACTIONS = """bootstrap init points status history render discover screen adjudicate inbox
ready reserve extend checkout check submit stage inspect observe decide merge hold reopen refresh""".split()


def status(g):
    return dict(seq=g["seq"], tip=g["tip"], gallery=g["gallery"]["directory"],
                tickets=[{k:v for k,v in r.items() if k not in ("review","patch","grant")}
                         for r in g["rows"].values()])


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=ACTIONS)
    p.add_argument("path",type=Path)
    p.add_argument("--demo",action="store_true")
    p.add_argument("--ticket",default="")
    p.add_argument("--actor",default="")
    p.add_argument("--input")
    p.add_argument("--expect")
    a=p.parse_args()
    cmd,root,actor,t=a.action,a.path.resolve(),a.actor.strip(),a.ticket
    if cmd=="bootstrap":
        return controller.bootstrap(root,a.demo)
    if cmd=="points":
        from .points import measure
        return measure(root)
    if cmd=="inspect":
        return evidence.inspect(root,a.expect)
    cfg=jsonfile(root/"project.json")
    db=root/"state.sqlite"
    if cmd=="init":
        need(not db.exists(),"ALREADY_INITIALIZED")
        g=controller.initialize(root,cfg)
        db.touch(mode=0o600,exist_ok=False)
    else:
        need(db.is_file(),"NOT_INITIALIZED")
    x={} if not a.input else (json.load(sys.stdin,object_pairs_hook=unique)
                              if a.input=="-" else jsonfile(a.input))
    need(type(x)==dict,"OBJECT_REQUIRED")
    raw=data(x)
    with sqlite3.connect(db,timeout=30) as con:
        con.execute("BEGIN IMMEDIATE")
        if cmd=="init":
            con.execute("CREATE TABLE events(seq INTEGER PRIMARY KEY,cmd,actor,ticket,request,state)")
            result=status(g)
        else:
            g=json.loads(con.execute("SELECT state FROM events ORDER BY seq DESC LIMIT 1").fetchone()[0])
            need(sha(data(cfg))==g["config"],"CONFIG_CHANGED")
            if cmd=="history":
                return list(con.execute("SELECT seq,cmd,actor,ticket FROM events ORDER BY seq"))
            if cmd=="render":
                new=evidence.gallery(root,cfg,g["model"])
                need(new["rgb"]==g["gallery"]["rgb"],"RENDER_CHANGED")
                g["gallery"]=new
            evidence.verify_gallery(root,g)
            if cmd=="status":
                return status(g)
            need(actor,"ACTOR_REQUIRED")
            if cmd in ("merge","reopen","render"):
                need(actor=="controller","CONTROLLER_REQUIRED")
            g["seq"]+=1
            if cmd=="render":
                result=status(g)
            else:
                result=controller.operate(root,cfg,g,cmd,actor,t,x)
                if cmd in ("screen","checkout","check") or (cmd=="inbox" and not result):
                    return result
                if cmd=="inbox":
                    t=result["id"]
        con.execute("INSERT INTO events VALUES(?,?,?,?,?,?)",(g["seq"],cmd,actor,t,raw,data(g)))
        return result


if __name__=="__main__":
    try:
        print(data(main()).decode())
    except (ValueError,TypeError,KeyError,AttributeError,IndexError,OverflowError,OSError,sqlite3.Error) as exc:
        print(str(exc),file=sys.stderr)
        sys.exit(2)
