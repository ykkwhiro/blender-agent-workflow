const assert=require('node:assert/strict');const fs=require('node:fs');
const crypto=require('node:crypto');const {spawnSync}=require('node:child_process');
const run=eval('('+fs.readFileSync('launcher/connector_control.js','utf8')+'\n)');
const defaultConfig={repository:'owner/sample',owner:'owner',state_ref:'heads/state/sample'};
const defaultBasis={branch:'work/sample-abc',commit:'b'.repeat(40),model_sha256:'e'.repeat(64)};
const hash=x=>crypto.createHash('sha256').update(x,'utf8').digest('hex');
function fixture(opts={}) {
 const config=opts.config||defaultConfig,basis=opts.board?.basis||defaultBasis,root='a'.repeat(40);
 const seed=opts.board||{version:3,project:'x',basis,active:{},seq:0};
 let tip=opts.history?'d'.repeat(40):root;
 const boards={[root]:structuredClone(seed),...(opts.sourceBoards||{})},parents={[root]:[],...(opts.sourceParents||{})};
 if(opts.history){boards[tip]={...seed,seq:1,transition:'1'.repeat(32)};parents[tip]=[{sha:root}];}
 let raceCommit=!!opts.raceCommit,raceComment=!!opts.raceComment,savedNote=null;
 let issues=opts.issues?structuredClone(opts.issues):[{number:1,title:'[高] test',body:'test',state:'open',user:{login:config.owner},comments:0,assignees:[],labels:[],locked:false,updated_at:'2026'}],notes=[],writes=0,reads=0,rootReads=0,noteReads=0,next=42;
 if(opts.issues)notes=issues.flatMap(i=>(i.notes||[]).map(c=>({...c,issue_url:"/issues/"+i.number})));
 if(opts.editComment||opts.raceCommit||opts.raceComment){issues[0].comments=1;notes=[{id:11,user:{login:config.owner},body:'old receipt',issue_url:'/issues/1'}];}
 const repoPath='/repos/'+config.repository;
 const api={get:async p=>{
  if(p==='/user')return {login:opts.badUser?'wrong':config.owner};
  if(p===repoPath)return {full_name:config.repository,owner:{login:config.owner},private:true,permissions:{push:true}};
  if(p===repoPath+'/git/ref/'+config.state_ref)return {ref:'refs/'+config.state_ref,object:{sha:tip}};
  if(p===repoPath+'/git/ref/heads/'+basis.branch)return {ref:'refs/heads/'+basis.branch,object:{sha:basis.commit}};
  if(p.startsWith(repoPath+'/git/ref/')){const source=p.slice((repoPath+'/git/ref/').length);if(opts.sourceRefs?.[source])return {ref:'refs/'+source,object:{sha:opts.sourceRefs[source]}};}
  if(p.includes('/git/commits/')){const rev=p.split('/').at(-1);if(!boards[rev])throw Error('UNKNOWN_COMMIT');return {sha:rev,parents:opts.badParent&&rev!==root&&rev===tip&&writes?[]:parents[rev]};}
  if(p.includes('/issues?')){reads++;return opts.change&&reads>1?issues.map(i=>({...i,title:'updated'})):issues;}
  if(p.includes('/issues/comments?')){noteReads++;return opts.editComment&&noteReads>1?notes.map(n=>({...n,body:'edited receipt'})):notes;}
  if(p.includes('/issues/comments/'))return notes.find(n=>n.id===Number(p.split('/').at(-1)));
  throw Error(p);
 },board:async(repo,rev)=>{
  if(rev===root)rootReads++;
  if(!boards[rev])throw Error('UNKNOWN_BOARD');
  if(opts.historyChanged&&rev===root&&rootReads>1)return {...boards[rev],tampered:true};
  if(opts.badBoard&&writes&&rev===tip&&rev!==root)return {...boards[rev],tampered:true};
  return structuredClone(boards[rev]);
 },createCommit:async(repo,parent,b)=>{writes++;assert.equal(parent,tip);const rev=crypto.createHash('sha1').update(parent+JSON.stringify(b)).digest('hex');boards[rev]=structuredClone(b);parents[rev]=[{sha:parent}];if(raceCommit){raceCommit=false;savedNote=structuredClone(notes[0]);notes[0].body="edited during commit";}return rev;},
 casRef:async(repo,ref,expected,newtip)=>{writes++;if(opts.conflict)return false;assert.equal(expected,tip);tip=newtip;return true;},
 comment:async(repo,issue,body)=>{writes++;const id=next++;notes.push({id,user:{login:opts.badReceipt?'not-owner':config.owner},body,issue_url:'/issues/'+issue});issues.find(i=>i.number===issue).comments++;if(raceComment){raceComment=false;savedNote=structuredClone(notes[0]);notes[0].body="edited during receipt";}return id;}};
 const plan=opts.plan|| (async x=>{
   let required=null;
   if(x.history){assert.deepEqual(JSON.parse(x.history_wire),{history:x.history,history_sources:x.history_sources,source_refs:x.source_refs});assert.equal(hash(x.history_wire),x.history_sha256);
     required={expected_sha:x.expected_sha,history_sha256:x.history_sha256,requires_authenticated_connector_readback:true};}
   const result={launch:x.action==='tick',run:x.action==='start',job:{role:'research'}};
   if(opts.noMutation)return {provisional:true,result,required_history:required,mutation:null};
   return {provisional:true,result,required_history:opts.badTop&&required?{...required,history_sha256:'0'.repeat(64)}:required,
    mutation:{repository:config.repository,ref:config.state_ref,expected_sha:x.expected_sha,force:false,
      board:{...x.board,seq:x.board.seq+1,transition:'2'.repeat(32),active:{test:{job:'test'}}},
      comment:{issue:'1',body:'receipt '+x.board.seq,expected_owner:config.owner},
      required_history:opts.badMutation&&required?{...required,history_sha256:'f'.repeat(64)}:opts.missingHistory?null:required}};
 });
 return {api,plan,config,get writes(){return writes},
   armRace(stage){if(stage==='commit')raceCommit=true;else raceComment=true;},
   restoreOldNote(){if(savedNote){const n=notes.findIndex(x=>x.id===savedNote.id);notes[n]=savedNote;savedNote=null;}},
   currentBoard(){return structuredClone(boards[tip]);}};
}
async function actualPlanner(){
 const file='config/example-whole.json',config=JSON.parse(fs.readFileSync(file,'utf8'));
 const seed=spawnSync('python',['-c',"import sys,json;sys.path.insert(0,'tests');from dispatch_drill import fixture;from studio.project import load;from studio.issue_store import initial;p=load();print(json.dumps({'board':initial(p),'issues':[fixture(1)]}))"],{encoding:'utf8'});
 assert.equal(seed.status,0,seed.stderr);const f0=JSON.parse(seed.stdout);
 const plan=async x=>{const p=spawnSync('python',['-m','studio.control','--config',file],{input:JSON.stringify(x),encoding:'utf8'});assert.equal(p.status,0,p.stdout+' '+p.stderr);return JSON.parse(p.stdout);};
 // Include Unicode and exponent-form float in an irrelevant historical field.
 // Wire hash agreement must not depend on Python/JS numeric reserialization.
 f0.board.fixture_wire={unicode:'日本語𐀀',value:1e-7};
 const f=fixture({config,board:f0.board,issues:f0.issues,plan});
 const invoke=(action,input={})=>run({config,action,input,api:f.api,plan:f.plan});
 const claim=await invoke('tick');assert(claim.confirmed&&claim.launch);
 const who={job:claim.job_id,thread:'research-native'};
 const start=await invoke('start',who);assert(start.confirmed&&start.run);
 const checked=await invoke('check',who);assert(checked.valid&&!checked.run);
 const done=await invoke('finish',{...who,comparison:start.job.comparison,verdict:'different',reason:'fixture distinction',reference:'fixture ref',method:'fixture',scope:['panel_left']});
 assert(done.confirmed&&done.state==='ready');assert.equal(f.writes,9);
 // Real old research connector recovery after CAS but before owner receipt.
 // No confirmed start means no worker ran; repair records the pending receipt,
 // does NOT grant another launch, and normal fail retires the old attempt.
 const g=fixture({config,board:f0.board,issues:f0.issues,plan});
 const call=(action,input={})=>run({config,action,input,api:g.api,plan:g.plan});
 const c=await call('tick');const w={job:c.job_id,thread:'research-native'};
 g.armRace('commit');const uncertain=await call('start',w);
 assert(uncertain.unknown&&!uncertain.run&&!uncertain.launch&&uncertain.comment_id===null);assert.equal(g.writes,5);
 g.restoreOldNote();
 const repaired=await call('repair',{seq:g.currentBoard().seq,sender_stopped:true});
 assert(repaired.confirmed&&!repaired.run&&!repaired.launch);const writes=g.writes;
 await assert.rejects(call('start',w),/ALREADY_STARTED|INVALID_PROPOSAL/);assert.equal(g.writes,writes);
 const stopped=await call('fail',{...w,reason:'host confirmed never launched'});
 assert(stopped.confirmed&&stopped.state==='failed'&&!stopped.run);
}
async function actualOriginPlanner(){
 const os=require('node:os'),path=require('node:path');const dir=fs.mkdtempSync(path.join(os.tmpdir(),'origin-fixture-'));
 const script=`
import sys,json,copy,tempfile
from pathlib import Path
sys.path.insert(0,"tests")
from studio.project import load,Project
from studio.issue_store import initial
from studio.api import data
from studio.dispatch import Queue
from rehearsal_store import Rehearsal
from dispatch_drill import fixture
from studio.component_migration import prepare
base=load();cfg=copy.deepcopy(base.cfg)
cfg["model"].update(strategy="typed_blender_v1",resources={"tint":{"type":"color","data":"M","users":["O"],"attribute":"Tint","indices":[0],"max_change":.1,"groups":["color"]}})
cfg["scopes"]={"tint":["tint"]};cfg["capacity"]["worker"]=2;cfg["total_limit"]=5;cfg["worker_ids"]=["one","two"];cfg["state_ref"]="heads/state/connector-origin";cfg["v2_compatible"]=False
target=Project(cfg)
with tempfile.TemporaryDirectory() as t:
 p=Path(t)/"state.json";p.write_bytes(data({"board":initial(base),"issues":{"1":fixture(1)}}));store=Rehearsal(p,base)
 a=Queue(store).handle("tick",{});who={"job":a["job_id"],"thread":"native-research"}
 Queue(store).handle("start",who);f=Queue(store).handle("fail",who|{"reason":"fixture stopped"})
 Queue(store).handle("retry",{"issue":a["job"]["issue"],"seq":f["seq"],"reason":"fixture retry"})
 b=store.state["board"];h=store.state["history"];seq=b["seq"]
 rev=lambda n:format(n+12345,"040x")
 migrated=prepare(base,target,rev(seq),b,store.state["issues"])
 print(json.dumps({"config":cfg,"board":migrated["board"],"issues":list(store.state["issues"].values()),
   "sourceBoards":{rev(n):h[str(n)] for n in range(seq+1)},"sourceParents":{rev(n):[{"sha":rev(n-1)}] if n else [] for n in range(seq+1)},
   "sourceRefs":{base.state_ref:rev(seq)}}))
`;
 const seed=spawnSync('python',['-c',script],{encoding:'utf8'});assert.equal(seed.status,0,seed.stderr);
 const origin=JSON.parse(seed.stdout);assert.equal(origin.board.seq,4);
 const file=path.join(dir,'private-fixture.json');
 try{
   const preparePlan=()=>async x=>{const p=spawnSync('python',['-m','studio.control','--config',file],{input:JSON.stringify(x),encoding:'utf8'});assert.equal(p.status,0,p.stdout+' '+p.stderr);return JSON.parse(p.stdout);};
   for(const legacy of [false,true]){
     const cfg=structuredClone(origin.config),board=structuredClone(origin.board);
     if(legacy){cfg.migration_origins_v1={[ 'a'.repeat(40) ]:board.migration_origin_v1};delete board.migration_origin_v1;}
     fs.writeFileSync(file,JSON.stringify(cfg));const f=fixture({...origin,config:cfg,board,plan:preparePlan()});
     const invoke=(action,input={})=>run({config:cfg,action,input,api:f.api,plan:f.plan});
     const claim=await invoke('tick');assert(claim.confirmed&&claim.launch);
     const started=await invoke('start',{job:claim.job_id,thread:'origin-research'});assert(started.confirmed&&started.run);
   }
   fs.writeFileSync(file,JSON.stringify(origin.config));
   const badRefs={...origin.sourceRefs};for(const k of Object.keys(badRefs))badRefs[k]='f'.repeat(40);
   const f=fixture({...origin,sourceRefs:badRefs,plan:preparePlan()});
   const claim=await run({config:origin.config,action:'tick',api:f.api,plan:f.plan});const w=f.writes;
   await assert.rejects(run({config:origin.config,action:'start',input:{job:claim.job_id,thread:'origin-research'},api:f.api,plan:f.plan}),/MIGRATION_ORIGIN_SOURCE_REF/);assert.equal(f.writes,w);
 }finally{fs.rmSync(dir,{recursive:true,force:true});}
}
(async()=>{
 let f=fixture();let o=await run({config:f.config,action:'tick',api:f.api,plan:f.plan,dryRun:true});assert(o.provisional);assert.equal(f.writes,0);
 o=await run({config:f.config,action:'tick',api:f.api,plan:f.plan});assert(o.confirmed&&o.launch);assert.equal(f.writes,3);
 for(const [opts,error,writes] of [[{conflict:true},/CAS_CONFLICT/,2],[{change:true},/SNAPSHOT_CHANGED/,0],[{badUser:true},/PRIVATE_OWNER_REQUIRED/,0]]){
  f=fixture(opts);await assert.rejects(run({config:f.config,action:'tick',api:f.api,plan:f.plan}),error);assert.equal(f.writes,writes);
 }
 for(const [opts,writes] of [[{badReceipt:true},3],[{badBoard:true},2],[{badParent:true},2],[{raceCommit:true},2],[{raceComment:true},3]]){
  f=fixture({history:true,...opts});o=await run({config:f.config,action:'start',api:f.api,plan:f.plan});
  assert(o.unknown&&o.reconcile&&!o.confirmed&&!o.run&&!o.launch);assert.equal(f.writes,writes);
  if(opts.raceCommit)assert.match(o.reason,/POST_CAS_ISSUES_CHANGED/);
  if(opts.raceComment)assert.match(o.reason,/FINAL_ISSUES_CHANGED/);
 }
 for(const [opts,error] of [[{badTop:true},/REQUIRED_HISTORY_DIGEST/],[{badMutation:true},/REQUIRED_HISTORY_DIGEST/],[{missingHistory:true},/REQUIRED_HISTORY_DIGEST/],[{historyChanged:true},/SNAPSHOT_CHANGED/],[{editComment:true},/SNAPSHOT_CHANGED/],[{noMutation:true},/PROVISIONAL_WITHOUT_MUTATION/]]){
  f=fixture({history:true,...opts});await assert.rejects(run({config:f.config,action:'start',api:f.api,plan:f.plan}),error);assert.equal(f.writes,0);
 }
 f=fixture({history:true});o=await run({config:f.config,action:'start',api:f.api,plan:f.plan});assert(o.confirmed&&o.run);assert.equal(f.writes,3);
 await actualPlanner();
 await actualOriginPlanner();
 console.log('PASS connector legacy tick, authenticated history lifecycle, actual Python planner wire hash, false digest/receipt/CAS/readback/history/comment drift rejected; post-CAS/after-receipt races unknown no-run; legitimate high-seq new/legacy origin verified');
})().catch(e=>{console.error(e);process.exit(1)});
