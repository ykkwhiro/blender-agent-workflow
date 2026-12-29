/* Run with Node. No real connector, GitHub, credentials or model I/O. */
const fs=require('fs'),assert=require('assert'),path=require('path');
const adapter=eval(fs.readFileSync(path.join(__dirname,'../launcher/monitor_connector.js'),'utf8'));
(async()=>{
  const config={repository:'owner/project',owner:'owner',state_ref:'heads/state/project'};
  const rev='1'.repeat(40),base='2'.repeat(40);
  const board={version:3,basis:{branch:'work/project-basis',commit:base}};
  let calls=[];
  const api={
    get:async url=>{
      calls.push(url);
      const x=url.slice('/repos/owner/project'.length);
      if(!x)return {full_name:config.repository,private:true,owner:{login:config.owner},permissions:{push:false}};
      if(x==='/git/ref/heads/state/project')return {ref:'refs/heads/state/project',object:{sha:rev}};
      if(x==='/git/ref/heads/work/project-basis')return {ref:'refs/heads/work/project-basis',object:{sha:base}};
      if(x.startsWith('/issues?state=all'))return [{number:1,title:'fixture',state:'open',user:{login:'owner'},body:'fixture',comments:1,assignees:[],labels:[],locked:false}];
      if(x.startsWith('/issues/comments?'))return [{id:10,issue_url:'https://api.github.com/repos/owner/project/issues/1',body:'fixture',user:{login:'owner'}}];
      throw Error('unexpected GET');
    },
    board:async (repo,sha)=>{assert.equal(repo,config.repository);assert.equal(sha,rev);return board;},
  };
  const input={config,api,inspect:async p=>p,previous:{fake:true},runtime:null,expect_runtime:true};
  let out=await adapter(input);
  assert.equal(out.snapshot.ref,rev);
  assert.equal(out.snapshot.issues['1'].notes.length,1);
  assert.equal(out.runtime,null);
  assert.equal(out.expect_runtime,true);
  assert.equal(out.previous.fake,true);
  assert(calls.filter(x=>x.endsWith('/git/ref/heads/state/project')).length===2);
  const orig=api.get;
  let n=0;
  api.get=async x=>x.endsWith('/git/ref/heads/state/project')&&++n===2?
     {ref:'refs/heads/state/project',object:{sha:'3'.repeat(40)}}:orig(x);
  out=await adapter(input);
  assert.equal(out.snapshot.error,'SNAPSHOT_CHANGED');
  api.get=async x=>x.includes('/issues/comments?')?[]:orig(x);
  out=await adapter(input);
  assert.equal(out.snapshot.error,'SNAPSHOT_CHANGED');
  console.log('PASS connector exact ref + basis, readonly without push permission, complete receipt count, ref-change and missing-receipt detection');
})().catch(e=>{console.error(e);process.exit(1)});
