import test from 'node:test'
import assert from 'node:assert/strict'
import {mkdir,mkdtemp,writeFile,readFile,rm,symlink,rename} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {digest,loadResult,readResult,saveResult} from '../src/pages/index.mjs'
import {localCall} from '../src/local-client.mjs'
import {callWithHistory} from '../src/host-history.mjs'

const system='tarot'
async function fixture(t) {
  const root=await mkdtemp(join(tmpdir(),'host-pages-'))
  const cwd=join(root,'local'), dir=join(root,'session')
  const url='http://127.0.0.1:45992'
  for(const [name,value] of Object.entries({HECRS_DSH_BRIEF_ROOT:root,HECRS_HUB_URL:url,TAROT_PLUGIN_DATA_DIR:cwd,TAROT_PLUGIN_MODE:'local'})) {
    const previous=process.env[name]
    process.env[name]=value
    t.after(()=>{if(previous==null)delete process.env[name];else process.env[name]=previous})
  }
  t.after(()=>rm(root,{recursive:true,force:true}))
  await mkdir(cwd)
  const owner='session', profile='dsh/local'
  const base=join(dir,'.hecrs-results',digest(owner),system)
  await mkdir(base,{recursive:true})
  const call={agent:{session:{id:owner,header:{cwd:dir}}},callId:'unique',turn:[owner,1],
    profile,cwd,ownerSessionId:profile}
  const index={conversation_id:owner,request_id:'turn',session_access:{url,token:'test-only'}}
  const indexFile=join(dir,'index.json')
  await writeFile(indexFile,JSON.stringify(index))
  const value={ok:true,data:{name:'历史盘',sequence:4}}
  const hash=digest(value),id='rp_'+hash, file=join(base,id+'.json')
  const text=JSON.stringify({owner,system,value,sha256:hash})
  await writeFile(file,text)
  return {call,id,value,file,text,index,indexFile,dir}
}

test('DSH can read an immutable host page without importing it or altering either store',async t=>{
  const {call,id,value,file,text,indexFile}=await fixture(t)
  t.mock.method(globalThis,'fetch',()=>assert.fail('page reads must be offline'))
  const page=await readResult(call,system,{record_id:id,pointer:'/data/name'})
  assert.equal(page.value,'历史盘')
  assert.equal(await readFile(file,'utf8'),text)
  const child={...call,agent:{session:{id:'child',header:{...call.agent.session.header,origin:'subagent',parentSession:'session'}}}}
  assert.deepEqual(await loadResult(child,system,id),value)
  await writeFile(indexFile,'{}')
  await assert.rejects(loadResult(call,system,id),/RESULT_NOT_FOUND/)
  assert.equal(await saveResult(call,system,value),id)
  assert.deepEqual(await loadResult(call,system,id),value)
})

test('foreign sessions, invalid bindings, symlinks and corrupt receipts fail closed',async t=>{
  const {call,id,file,text,index,indexFile}=await fixture(t)
  const reject=()=>assert.rejects(loadResult(call,system,id),/RESULT_(NOT_FOUND|INVALID)/)
  for(const entry of [{conversation_id:'other'},{request_id:''},{session_access:{}},
    {session_access:{url:'http://127.0.0.1:9998',token:'test-only'}}]){
    await writeFile(indexFile,JSON.stringify({...index,...entry}))
    await reject()
  }
  await writeFile(indexFile,JSON.stringify(index))
  const data=JSON.parse(text)
  for(const edit of [{owner:'other'},{system:'other'},{sha256:'0'.repeat(64)},{value:{ok:false}}]){
    await writeFile(file,JSON.stringify({...data,...edit}))
    await reject()
  }
  await writeFile(file,text)
  await rename(file,file+'.link')
  await symlink(file+'.link',file)
  await reject()
})

test('a broken local page cannot be hidden by a correct host page',async t=>{
  const {call,id,value}=await fixture(t)
  await saveResult(call,system,value)
  await writeFile(join(call.cwd,'result-pages',digest(call.ownerSessionId),system,id+'.json'),'{')
  await assert.rejects(loadResult(call,system,id),/RESULT_NOT_FOUND/)
})

test('only an explicit local miss may use the matching Hub lease, with no retry on denial',async t=>{
  const {call,index,indexFile}=await fixture(t)
  const [op,args,code,reply]=['tarot_read_v1',{question:'第一张牌呢？',followup_cast_id:'prior'},'TAROT_CAST_NOT_FOUND',
    {ok:true,system,tool:'tarot_read_v1',conversation_id:'session',chart_id:'prior',result:{original_json:{facts:{cast_id:'prior'}}}}]
  const missing=async()=>({ok:false,code})
  const run=local=>callWithHistory(local,op,args,call)
  let hits=0, payload, status=403
  t.mock.method(globalThis,'fetch',async(url,init)=>{
    hits++
    payload={url,auth:init.headers.authorization,redirect:init.redirect,...JSON.parse(init.body)}
    return Response.json(status===200?reply:{ok:false,code:'unauthorized'},{status})
  })
  const success={ok:true,local:true}
  assert.equal(await run(async()=>success),success)
  assert.equal((await run(async()=>({ok:false,code:'INVALID_INPUT'}))).code,'INVALID_INPUT')
  delete process.env.HECRS_HUB_URL
  assert.equal((await run(missing)).code,code)
  process.env.HECRS_HUB_URL=index.session_access.url
  await writeFile(indexFile,JSON.stringify({...index,conversation_id:'other'}))
  assert.equal((await run(missing)).code,code)
  assert.equal(hits,0)
  await writeFile(indexFile,JSON.stringify(index))
  assert.equal((await run(missing)).code,'unauthorized')
  assert.equal(hits,1)
  assert.deepEqual(payload,{url:index.session_access.url+'/plugins/invoke',auth:'Bearer test-only',
    redirect:'error',plugin:system,operation:op,payload:args,session_id:'session',request_id:'turn',call_id:'unique'})
  status=200
  assert.deepEqual(await run(missing),reply)
  assert.equal(hits,2)
  reply.conversation_id='other'
  assert.equal((await run(missing)).code,'RESULT_INVALID')
})

test('implicit followup with multiple host spreads requests clarification without drawing again',async t=>{
  const {call,file}=await fixture(t)
  const add=async id=>{
    const value={ok:true,system,tool:'tarot_read_v1',conversation_id:'session',chart_id:id,
      result:{original_json:{facts:{cast_id:id}}}}
    const sha256=digest(value)
    await writeFile(join(file,'..','rp_'+sha256+'.json'),JSON.stringify({owner:'session',system,sha256,value}))
    return value
  }
  const one=await add('one')
  const post=t.mock.method(globalThis,'fetch',async()=>Response.json(one))
  const question='继续原牌阵，还要注意什么？'
  const request=()=>callWithHistory(localCall,'tarot_read_v1',{question},{...call,source:question})
  assert.deepEqual(await request(),one)
  assert.equal(JSON.parse(post.mock.calls[0].arguments[1].body).payload.followup_cast_id,'one')
  await add('two')
  assert.equal((await request()).code,'TAROT_FOLLOWUP_REQUIRED')
  assert.equal(post.mock.callCount(),1)
})

test('a missing or untrusted host never changes normal independent operation',async t=>{
  const {call,id,index,indexFile}=await fixture(t)
  t.mock.method(globalThis,'fetch',()=>assert.fail('unexpected HTTP call'))
  const mcp={...call,profile:'mcp/standalone'}
  await assert.rejects(loadResult(mcp,system,id),/RESULT_NOT_FOUND/)
  const other={...call,agent:{session:{...call.agent.session,id:'foreign'}},turn:['foreign',1]}
  await assert.rejects(loadResult(other,system,id),/RESULT_NOT_FOUND/)
  const [op,args,code]=['tarot_read_v1',{question:'第一张牌呢？',followup_cast_id:'prior'},'TAROT_CAST_NOT_FOUND',
    {ok:true,system,tool:'tarot_read_v1',conversation_id:'session',chart_id:'prior',result:{original_json:{facts:{cast_id:'prior'}}}}]
  const fail=async()=>({ok:false,code})
  assert.equal((await callWithHistory(fail,op,args,mcp)).code,code)
  await writeFile(indexFile,JSON.stringify({...index,session_access:{url:'http://127.0.0.1:8080',token:'test-only'}}))
  assert.equal((await callWithHistory(fail,op,args,call)).code,code)
})

test('DSH resolves named spreads across both stores and never substitutes for an expired one',async t=>{
  const {call,file}=await fixture(t)
  let seq=0
  const run=(question,args={})=>callWithHistory(localCall,'tarot_read_v1',{question,...args},
    {...call,source:question,turn:['session',++seq],callId:String(seq)})
  const local=await run('项目进度如何？',{template_id:'past_present_future'})
  assert.ok(local.chart_id)
  const id='cast_'+'b'.repeat(32)
  const reading={template_id:'relationship_7',question:'感情现状如何？'}
  const old={ok:true,system,tool:'tarot_read_v1',conversation_id:'session',chart_id:id,
    result:{original_json:{facts:{cast_id:id,reading,spread:{name:'关系阵'}}}}}
  const save=async value=>{
    const sha256=digest(value)
    await writeFile(join(file,'..','rp_'+sha256+'.json'),JSON.stringify({owner:'session',system,sha256,value}))
  }
  await save(old)
  await save({...old,record_id:'second-receipt'})
  const post=t.mock.method(globalThis,'fetch',async(url,init)=>{
    assert.equal(JSON.parse(init.body).payload.followup_cast_id,id)
    return Response.json(old)
  })
  assert.equal((await run('继续原牌阵，还要注意什么？')).code,'TAROT_FOLLOWUP_REQUIRED')
  assert.equal((await run('继续原牌阵，项目进度如何的第二张牌意味着什么？')).chart_id,local.chart_id)
  assert.equal(post.mock.callCount(),0)
  for(const label of ['关系阵','relationship_7','感情现状如何']){
    assert.equal((await run('继续原牌阵，'+label+'的第二张牌意味着什么？')).chart_id,id)
  }
  assert.equal(post.mock.callCount(),3)
  old.result.original_json.metadata={cache_expires_at:'2000-01-01T00:00:00Z'}
  await save(old)
  assert.equal((await run('继续原牌阵，关系阵的第二张牌意味着什么？')).code,'TAROT_FOLLOWUP_EXPIRED')
  assert.equal((await run('继续原牌阵，还要注意什么？')).chart_id,local.chart_id)
  assert.equal(post.mock.callCount(),3)
})

test('a foreign conversation in an otherwise valid page cannot trigger a draw or a Hub call',async t=>{
  const {call,file}=await fixture(t)
  const value={system,tool:'tarot_read_v1',conversation_id:'other',chart_id:'old',
    result:{original_json:{facts:{cast_id:'old'}}}}
  const sha256=digest(value)
  await writeFile(join(file,'..','rp_'+sha256+'.json'),JSON.stringify({owner:'session',system,sha256,value}))
  const question='继续原牌阵，还要注意什么？'
  t.mock.method(globalThis,'fetch',()=>assert.fail('unexpected HTTP call'))
  await assert.rejects(callWithHistory(localCall,'tarot_read_v1',{question},{...call,source:question}),/RESULT_NOT_FOUND/)
})

test('a Hub follow-up saved locally changes the last reference without extending its expiry',async t=>{
  const {call,file}=await fixture(t)
  const at=Date.now()/1000, id='cast_'+'c'.repeat(32)
  const old={ok:true,system,tool:'tarot_read_v1',conversation_id:'session',chart_id:id,created_at:at-3700,
    result:{original_json:{status:'succeeded',metadata:{cache_expires_at:new Date((at-100)*1000).toISOString()},
      facts:{cast_id:id,reading:{template_id:'relationship_7',question:'感情现状如何？'}}}}}
  const sha256=digest(old)
  await writeFile(join(file,'..','rp_'+sha256+'.json'),JSON.stringify({owner:'session',system,sha256,value:old}))
  const localPage=structuredClone(old)
  localPage.result.frontend_json={interpretation_history:[
    {created_at:at-20,status:'failed'},{created_at:at-200,status:'succeeded'}]}
  await saveResult(call,system,localPage)
  const probe=async(op,args,ctx,history)=>history===true?{ok:false,code:'HOST_FOLLOWUP'}:history
  const hints=await callWithHistory(probe,'tarot_read_v1',{question:'继续原牌阵，还要注意什么？'},call)
  assert.equal(hints.length,1)
  assert.equal(hints[0].last_used,at-200)
  assert.equal(hints[0].expires,Date.parse(old.result.original_json.metadata.cache_expires_at))
})

test('implicit selection covers every host batch and local follow-up page',async t=>{
  const {call,file}=await fixture(t)
  const ids=new Set()
  for(let i=0;i<515;i++) {
    const id='cast_'+String(i).padStart(32,'0')
    ids.add(id)
    const question=i===300?'进度 如何？':'其他事项'+i
    const value={ok:true,system,tool:'tarot_read_v1',conversation_id:'session',chart_id:id,
      result:{original_json:{facts:{cast_id:id,reading:{question,template_id:'relationship_7'}}}}}
    const sha256=digest(value)
    await writeFile(join(file,'..','rp_'+sha256+'.json'),JSON.stringify({owner:'session',system,sha256,value}))
    await saveResult(call,system,{...value,created_at:i+1})
  }
  const question='继续原牌阵，进度如何，还要注意什么？'
  const probe=async(op,args,ctx,history)=>history===true?{ok:false,code:'HOST_FOLLOWUP'}:history
  const rows=await callWithHistory(probe,'tarot_read_v1',{question},{...call,source:question})
  assert.equal(rows.length,ids.size)
  assert.deepEqual(new Set(rows.map(row=>row.cast_id)),ids)
  assert.ok(rows.every(row=>row.last_used===Number(row.cast_id.slice(5))+1))
  assert.equal(rows.find(row=>row.cast_id.endsWith('0300')).question,'进度 如何？')
})

test('a changed lease during history discovery cannot trigger a new reading',async t=>{
  const {call,index,indexFile}=await fixture(t)
  t.mock.method(globalThis,'fetch',()=>assert.fail('unexpected Hub call'))
  const probe=async(op,args,ctx,history)=>{
    assert.equal(history,true)
    await writeFile(indexFile,JSON.stringify({...index,request_id:'different'}))
    return {ok:false,code:'HOST_FOLLOWUP'}
  }
  await assert.rejects(callWithHistory(probe,'tarot_read_v1',{question:'继续原牌阵'},call),/RESULT_ACCESS_DENIED/)
})
