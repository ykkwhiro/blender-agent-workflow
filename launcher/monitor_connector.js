/* Trusted read-only adapter for an existing GitHub connector.
 * The caller supplies authenticated GETs, a ref-pinned file read, local
 * studio.monitor invocation, and optional execution observations.
 * Never calls issue/ref writes or dispatch methods.
 */
async ({config,api,inspect,runtime=null,previous=null,thresholds={},expect_runtime=false}) => {
  const {repository,owner,state_ref:ref}=config;
  if (!repository || repository.split('/')[0] !== owner || !/^heads\/state\/[A-Za-z0-9_.-]+$/.test(ref)) throw Error('CONFIG');
  const repoPath='/repos/'+repository;
  const get=path=>api.get(repoPath+path);
  const pages=async path=>{
    const all=[];
    for(let i=1;i<=100;i++){
      const batch=await get(path+(path.includes('?')?'&':'?')+'per_page=100&page='+i);
      if(!Array.isArray(batch))throw Error('BAD_PAGE');
      all.push(...batch);
      if(batch.length<100)return all;
    }
    throw Error('PAGINATION_LIMIT');
  };
  const tip=async()=>{
    const r=await get('/git/ref/'+ref);
    if(r.ref!=='refs/'+ref||!(/^[0-9a-f]{40}$/.test(r.object?.sha)))throw Error('BAD_REF');
    return r.object.sha;
  };
  let snapshot;
  try{
    const repo=await get('');
    if(repo.full_name!==repository || repo.private!==true || repo.owner?.login!==owner)throw Error('PRIVATE_REPO_REQUIRED');
    const rev=await tip();
    const board=await api.board(repository,rev);
    const issues={};
    for(const i of await pages('/issues?state=all')){
      if(i.pull_request)continue;
      const n=String(i.number);
      if(!/^[1-9][0-9]*$/.test(n)||issues[n])throw Error('DUPLICATE_OR_INVALID_ISSUE');
      issues[n]={number:i.number,title:i.title,state:i.state,user:{login:i.user?.login},
        assignees:i.assignees,labels:i.labels,body:i.body,comments:i.comments,locked:i.locked,updated_at:i.updated_at,notes:[]};
    }
    for(const c of await pages('/issues/comments')){
      const n=c.issue_url.split('/').at(-1);
      if(issues[n])issues[n].notes.push({id:c.id,user:{login:c.user?.login},body:c.body});
    }
    for(const i of Object.values(issues)){
      if(i.notes.length!==i.comments||new Set(i.notes.map(c=>c.id)).size!==i.comments)throw Error('SNAPSHOT_CHANGED');
    }
    const branch=await get('/git/ref/heads/'+board.basis.branch);
    if(branch.ref!=='refs/heads/'+board.basis.branch||branch.object.sha!==board.basis.commit||await tip()!==rev)throw Error('SNAPSHOT_CHANGED');
    snapshot={ref:rev,board,issues,captured_at:new Date().toISOString()};
  }catch(e){
    // The monitor turns observation failure into an explicit finding and
    // preserves previously unresolved incidents; no live retry here.
    snapshot={error:String(e.message||e).slice(0,180)};
  }
  return inspect({snapshot,runtime,previous,thresholds,expect_runtime});
}
