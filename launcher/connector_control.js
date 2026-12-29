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
  // SHA-256 over exact UTF-8 history wire, with no Node/WebCrypto
  // dependency (this bridge also runs in the injected connector isolate).
  const sha256=wire=>{
    const bytes=[];
    for(const ch of wire){const p=ch.codePointAt(0);if(p<128)bytes.push(p);
      else if(p<2048)bytes.push(192|(p>>6),128|(p&63));
      else if(p<65536)bytes.push(224|(p>>12),128|((p>>6)&63),128|(p&63));
      else bytes.push(240|(p>>18),128|((p>>12)&63),128|((p>>6)&63),128|(p&63));}
    const bitLength=bytes.length*8,n=Math.ceil((bytes.length+9)/64)*64;
    const b=new Uint8Array(n);b.set(bytes);b[bytes.length]=128;
    const dv=new DataView(b.buffer);dv.setUint32(n-8,Math.floor(bitLength/4294967296));dv.setUint32(n-4,bitLength>>>0);
    const k=[0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2];
    const h=[0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19],w=new Uint32Array(64);
    const r=(x,s)=>(x>>>s)|(x<<(32-s));
    for(let off=0;off<n;off+=64){
      for(let j=0;j<16;j++)w[j]=dv.getUint32(off+4*j);
      for(let j=16;j<64;j++){const x=w[j-15],y=w[j-2];w[j]=(w[j-16]+(r(x,7)^r(x,18)^(x>>>3))+w[j-7]+(r(y,17)^r(y,19)^(y>>>10)))>>>0;}
      let [a,c,d,e,f,g,i,l]=h;
      for(let j=0;j<64;j++){const t1=(l+(r(f,6)^r(f,11)^r(f,25))+((f&g)^((~f)&i))+k[j]+w[j])>>>0;
        const t2=((r(a,2)^r(a,13)^r(a,22))+((a&c)^(a&d)^(c&d)))>>>0;
        l=i;i=g;g=f;f=(e+t1)>>>0;e=d;d=c;c=a;a=(t1+t2)>>>0;}
      [a,c,d,e,f,g,i,l].forEach((v,j)=>h[j]=(h[j]+v)>>>0);
    }
    return h.map(v=>v.toString(16).padStart(8,'0')).join('');
  };
  const lifecycle=new Set(['start','check','finish','resume','release','fail']);
  const needsHistory=lifecycle.has(action);
  const validRef=v=>typeof v==='string'&&/^[a-f0-9]{40}$/.test(v);
  const pages=async path=>{const all=[];for(let page=1;page<=100;page++){const batch=await get(path+(path.includes('?')?'&':'?')+`per_page=100&page=${page}`);if(!Array.isArray(batch))throw Error('BAD_PAGE');all.push(...batch);if(batch.length<100)return all;}throw Error('PAGINATION_LIMIT');};
  const refTip=async()=>{const v=await get('/git/ref/'+ref);if(v.ref!==`refs/${ref}`||!validRef(v.object?.sha))throw Error('WRONG_REF');return v.object.sha;};
  const collectHistory=async(tip,tipBoard)=>{
    const seen=new Set(),history_sources={},source_refs={};
    const chain=async(start,startBoard,refName,depth)=>{
      if(depth>16)throw Error('TRUSTED_HISTORY_ORIGIN_CYCLE');
      const history=[];let revision=start,seq=startBoard.seq;
      if(!Number.isSafeInteger(seq)||seq<0)throw Error('TRUSTED_HISTORY_SEQUENCE');
      while(revision!==null){
        if(!validRef(revision)||seen.has(revision))throw Error('TRUSTED_HISTORY_CHAIN');
        seen.add(revision);
        const commit=await get('/git/commits/'+revision);
        if(commit.sha!==revision||!Array.isArray(commit.parents)||commit.parents.length>1)throw Error('TRUSTED_HISTORY_CHAIN');
        const parent=commit.parents.length?commit.parents[0].sha:null;
        if(parent!==null&&!validRef(parent))throw Error('TRUSTED_HISTORY_CHAIN');
        const board=revision===start?startBoard:await api.board(repository,revision);
        if(!board||board.seq!==seq)throw Error('TRUSTED_HISTORY_SEQUENCE');
        history.push({revision,parent,board});
        if(parent===null){
          const embedded=board.migration_origin_v1,legacy=config.migration_origins_v1?.[revision];
          if(embedded&&legacy&&stable(embedded)!==stable(legacy))throw Error('MIGRATION_ORIGIN_CONFLICT');
          const origin=embedded||legacy;
          if(origin){
            if(origin.kind!=='component-separate-ref-v1'||!/^heads\/state\/[A-Za-z0-9_.-]+$/.test(origin.source_ref)||
               origin.source_ref===refName||!validRef(origin.source_revision)||origin.source_seq!==seq)
               throw Error('MIGRATION_ORIGIN_SCHEMA');
            const source=await get('/git/ref/'+origin.source_ref);
            if(source.ref!=='refs/'+origin.source_ref||source.object?.sha!==origin.source_revision)
               throw Error('MIGRATION_ORIGIN_SOURCE_REF');
            source_refs[origin.source_ref]=origin.source_revision;
            const sb=await api.board(repository,origin.source_revision);
            history_sources[origin.source_revision]=await chain(origin.source_revision,sb,origin.source_ref,depth+1);
          }else if(seq!==0&&seq!==1)throw Error('TRUSTED_HISTORY_TRUNCATED');
        }
        revision=parent;seq--;
      }
      return history;
    };
    const history=await chain(tip,tipBoard,ref,0);
    const history_wire=stable({history,history_sources,source_refs}),history_sha256=sha256(history_wire);
    return {history,history_sources,source_refs,history_wire,history_sha256};
  };
  const snapshot=async()=>{
    const repo=await get(''),user=await api.get('/user');
    if(user.login!==owner||repo.full_name!==repository||repo.owner.login!==owner||repo.private!==true||repo.permissions?.push!==true)throw Error('PRIVATE_OWNER_REQUIRED');
    const expected_sha=await refTip();
    const board=await api.board(repository,expected_sha);
    if(board.version!==3)throw Error('MIGRATION_REQUIRED');
    const issues={};
    for(const i of await pages('/issues?state=all'))if(!i.pull_request){const n=String(i.number);if(issues[n])throw Error('DUPLICATE_ISSUE');issues[n]={number:i.number,title:i.title,state:i.state,user:{login:i.user?.login},assignees:i.assignees,labels:i.labels,body:i.body,comments:i.comments,locked:i.locked,updated_at:i.updated_at,notes:[]};}
    for(const c of await pages('/issues/comments')){const n=c.issue_url.split('/').at(-1);if(issues[n])issues[n].notes.push({id:c.id,user:{login:c.user?.login},body:c.body,updated_at:c.updated_at??null});}
    for(const i of Object.values(issues)){i.notes.sort((a,b)=>a.id-b.id);if(i.notes.length!==i.comments||new Set(i.notes.map(c=>c.id)).size!==i.comments)throw Error('SNAPSHOT_CHANGED');}
    const history=needsHistory?await collectHistory(expected_sha,board):{};
    const branch=await get('/git/ref/heads/'+board.basis.branch);
    if(branch.ref!==`refs/heads/${board.basis.branch}`||branch.object.sha!==board.basis.commit||await refTip()!==expected_sha)throw Error('SNAPSHOT_CHANGED');
    return {action,input,expected_sha,board,issues,basis_branch:{name:board.basis.branch,commit:{sha:branch.object.sha}},authorization:{repository,owner,private:true,push:true},...history};
  };
  const before=await snapshot();
  const proposal=await plan(before);
  if(!proposal?.provisional||!proposal.result)throw Error('INVALID_PROPOSAL');
  const m=proposal.mutation;
  const required=needsHistory?{expected_sha:before.expected_sha,history_sha256:before.history_sha256,
                               requires_authenticated_connector_readback:true}:null;
  if(needsHistory&&stable(proposal.required_history)!==stable(required))throw Error('REQUIRED_HISTORY_DIGEST');
  if(needsHistory&&m&&stable(m.required_history)!==stable(required))throw Error('REQUIRED_HISTORY_DIGEST');
  if(!needsHistory&&(proposal.required_history!=null||m?.required_history!=null))throw Error('UNEXPECTED_HISTORY');
  if(!m){if(proposal.result.run||proposal.result.launch)throw Error('PROVISIONAL_WITHOUT_MUTATION');return proposal.result;}
  if(m.repository!==repository||m.ref!==ref||m.expected_sha!==before.expected_sha||m.force!==false||!m.comment||m.comment.expected_owner!==owner)throw Error('INVALID_MUTATION');
  if(m.board.version!==3||m.board.project!==before.board.project||stable(m.board.basis)!==stable(before.board.basis)||m.board.seq!==before.board.seq+1)throw Error('RESEARCH_MUTATED_BASIS');
  if(stable(m.board.durable_runtime_v1??null)!==stable(before.board.durable_runtime_v1??null))throw Error('RESEARCH_MUTATED_DURABLE');
  if(dryRun)return {provisional:true,result:proposal.result,mutation:{expected_sha:m.expected_sha,role:proposal.result.job?.role,ref,force:false,active:Object.keys(m.board.active).length}};
  // A second complete consistent snapshot checks all issue data and basis, not only the chosen ticket.
  const current=await snapshot();if(stable(current)!==stable(before))throw Error('SNAPSHOT_CHANGED');
  const comment=m.comment;
  if(!current.issues[comment.issue]||current.issues[comment.issue].notes.some(c=>c.body===comment.body&&c.user.login===owner))throw Error('RECEIPT_EXISTS');
  const tip=await api.createCommit(repository,before.expected_sha,m.board);
  if(!/^[a-f0-9]{40}$/.test(tip))throw Error('BAD_COMMIT');
  const moved=await api.casRef(repository,ref,before.expected_sha,tip);if(moved!==true||await refTip()!==tip)throw Error('CAS_CONFLICT_OR_UNKNOWN');
  let id=null;
  const unknown=phase=>({confirmed:false,unknown:true,run:false,launch:false,reconcile:true,
                         commit:tip,comment_id:id,reason:phase});
  const checkHistoryAndBoard=async captured=>{
    if(captured.expected_sha!==tip||stable(captured.board)!==stable(m.board)||
       stable(captured.basis_branch)!==stable(before.basis_branch))throw Error('POST_CAS_BOARD_CHANGED');
    const published=await get('/git/commits/'+tip);
    if(published.sha!==tip||!Array.isArray(published.parents)||published.parents.length!==1||
       published.parents[0].sha!==before.expected_sha||stable(await api.board(repository,tip))!==stable(m.board)||
       await refTip()!==tip)throw Error('CAS_READBACK_UNKNOWN');
    if(needsHistory&&(!Array.isArray(captured.history)||captured.history[0]?.revision!==tip||
       captured.history[0]?.parent!==before.expected_sha||stable(captured.history.slice(1))!==stable(before.history)||
       stable(captured.history_sources)!==stable(before.history_sources)||stable(captured.source_refs)!==stable(before.source_refs)))
      throw Error('POST_CAS_HISTORY_CHANGED');
  };
  try{
    // The Git CAS does not freeze mutable Issue owner comments. Re-read every
    // historical receipt before publishing the expected owner receipt.
    const preReceipt=await snapshot();await checkHistoryAndBoard(preReceipt);
    if(stable(preReceipt.issues)!==stable(before.issues))throw Error('POST_CAS_ISSUES_CHANGED');
    // No retry on uncertain external send; board.pending remains repair record.
    id=await api.comment(repository,Number(comment.issue),comment.body);
    if(!Number.isInteger(id))throw Error('COMMENT_UNCERTAIN');
    const ack=await get('/issues/comments/'+id);
    if(ack.body!==comment.body||ack.user.login!==owner||!ack.issue_url.endsWith('/'+comment.issue))
      throw Error('COMMENT_UNCERTAIN');
    // A second complete readback AFTER the comment closes the race in the
    // post-CAS window. Only the expected new owner note may be added.
    const final=await snapshot();await checkHistoryAndBoard(final);
    const expected=JSON.parse(JSON.stringify(before.issues)),got=JSON.parse(JSON.stringify(final.issues));
    const target=expected[comment.issue],actual=got[comment.issue];
    if(!target||!actual||!actual.notes.some(n=>n.id===id&&n.user.login===owner&&n.body===comment.body))
      throw Error('FINAL_RECEIPT_MISSING');
    const newNote={id,user:{login:owner},body:comment.body,updated_at:ack.updated_at??null};
    target.notes.push(newNote);target.notes.sort((a,b)=>a.id-b.id);target.comments++;
    // GitHub updates the target Issue timestamp when adding the expected note.
    // All old note bodies, identities and versions remain exact.
    delete target.updated_at;delete actual.updated_at;
    if(stable(expected)!==stable(got))throw Error('FINAL_ISSUES_CHANGED');
    if(await refTip()!==tip)throw Error('FINAL_REF_CHANGED');
    return {...proposal.result,confirmed:true,commit:tip,comment_id:id};
  }catch(e){return unknown(String(e.message||e).slice(0,180));}
}
