/* Trusted connector bridge for studio.control. No Issue text is evaluated.
 * Contract: caller supplies authenticated GitHub API verbs and an isolated
 * invocation of the pinned Python planner. A provisional proposal is never
 * treated as a launch result until the exact CAS and owner receipt are verified.
 */
async ({config, action, input={}, api, plan, dryRun=false}) => {
  const {repository, owner, state_ref:ref} = config;
  if (!repository || repository.split('/')[0] !== owner || !/^heads\/state\/[A-Za-z0-9_.-]+$/.test(ref)) throw Error('CONFIG');
  const repoPath=`/repos/${repository}`;
  const get=path=>api.get(repoPath+path);
  const stable=x=>x===null||typeof x!=='object'?JSON.stringify(x):Array.isArray(x)?'['+x.map(stable).join(',')+']':'{'+Object.keys(x).sort().map(k=>JSON.stringify(k)+':'+stable(x[k])).join(',')+'}';
  const pages=async path=>{const all=[];for(let page=1;page<=100;page++){const batch=await get(path+(path.includes('?')?'&':'?')+`per_page=100&page=${page}`);if(!Array.isArray(batch))throw Error('BAD_PAGE');all.push(...batch);if(batch.length<100)return all;}throw Error('PAGINATION_LIMIT');};
  const refTip=async()=>{const v=await get('/git/ref/'+ref);if(v.ref!==`refs/${ref}`)throw Error('WRONG_REF');return v.object.sha;};
  const snapshot=async()=>{
    const repo=await get('');
    if(repo.full_name!==repository||repo.owner.login!==owner||repo.private!==true||repo.permissions?.push!==true)throw Error('PRIVATE_OWNER_REQUIRED');
    const expected_sha=await refTip();
    const board=await api.board(repository,expected_sha);
    if(board.version!==3)throw Error('MIGRATION_REQUIRED');
    const issues={};
    for(const i of await pages('/issues?state=all'))if(!i.pull_request){const n=String(i.number);if(issues[n])throw Error('DUPLICATE_ISSUE');issues[n]={number:i.number,title:i.title,state:i.state,user:{login:i.user?.login},assignees:i.assignees,labels:i.labels,body:i.body,comments:i.comments,locked:i.locked,updated_at:i.updated_at,notes:[]};}
    for(const c of await pages('/issues/comments')){const n=c.issue_url.split('/').at(-1);if(issues[n])issues[n].notes.push({id:c.id,user:{login:c.user?.login},body:c.body});}
    for(const i of Object.values(issues)){i.notes.sort((a,b)=>a.id-b.id);if(i.notes.length!==i.comments||new Set(i.notes.map(c=>c.id)).size!==i.comments)throw Error('SNAPSHOT_CHANGED');}
    const branch=await get('/git/ref/heads/'+board.basis.branch);
    if(branch.ref!==`refs/heads/${board.basis.branch}`||branch.object.sha!==board.basis.commit||await refTip()!==expected_sha)throw Error('SNAPSHOT_CHANGED');
    return {action,input,expected_sha,board,issues,basis_branch:{name:board.basis.branch,commit:{sha:branch.object.sha}},authorization:{repository,owner,private:true,push:true}};
  };
  const before=await snapshot();
  const proposal=await plan(before);
  if(!proposal?.provisional||!proposal.result)throw Error('INVALID_PROPOSAL');
  const m=proposal.mutation;
  if(!m)return proposal.result;
  if(m.repository!==repository||m.ref!==ref||m.expected_sha!==before.expected_sha||m.force!==false||!m.comment||m.comment.expected_owner!==owner)throw Error('INVALID_MUTATION');
  if(m.board.version!==3||m.board.project!==before.board.project||stable(m.board.basis)!==stable(before.board.basis))throw Error('RESEARCH_MUTATED_BASIS');
  if(dryRun)return {provisional:true,result:proposal.result,mutation:{expected_sha:m.expected_sha,role:proposal.result.job?.role,ref,force:false,active:Object.keys(m.board.active).length}};
  // A second complete consistent snapshot checks all issue data and basis, not only the chosen ticket.
  const current=await snapshot();if(stable(current)!==stable(before))throw Error('SNAPSHOT_CHANGED');
  const comment=m.comment;
  if(!current.issues[comment.issue]||current.issues[comment.issue].notes.some(c=>c.body===comment.body&&c.user.login===owner))throw Error('RECEIPT_EXISTS');
  const tip=await api.createCommit(repository,before.expected_sha,m.board);
  if(!/^[a-f0-9]{40}$/.test(tip))throw Error('BAD_COMMIT');
  const moved=await api.casRef(repository,ref,before.expected_sha,tip);if(moved!==true||await refTip()!==tip)throw Error('CAS_CONFLICT_OR_UNKNOWN');
  // No retry on uncertain external send; board.pending remains the repair record.
  const id=await api.comment(repository,Number(comment.issue),comment.body);
  if(!Number.isInteger(id))throw Error('COMMENT_UNCERTAIN');
  const ack=await get('/issues/comments/'+id);if(ack.body!==comment.body||ack.user.login!==owner||!ack.issue_url.endsWith('/'+comment.issue))throw Error('COMMENT_UNCERTAIN');
  return {...proposal.result,confirmed:true,commit:tip,comment_id:id};
}
