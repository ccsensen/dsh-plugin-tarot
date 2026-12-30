// The DSH session, never model arguments or a local profile override, owns host files.
import {createHash} from 'node:crypto'
import {constants} from 'node:fs'
import {lstat,open,opendir} from 'node:fs/promises'
import {homedir} from 'node:os'
import {isAbsolute,join,resolve} from 'node:path'

const system='tarot'
// One file is decoded at a time. These are also the thresholds for
// renewing the session check during a long directory scan.
const maxPageBytes=64*1024*1024
const batchFiles=512
const digest=value=>createHash('sha256').update(JSON.stringify(value)).digest('hex')
const missing=()=>Error('RESULT_NOT_FOUND')
const pageId=/^rp_[0-9a-f]{64}$/

async function readJson(path,limit) {
  const file=await open(path,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK)
  try {
    const stat=await file.stat()
    if(!stat.isFile() || stat.size>limit)throw missing()
    return JSON.parse(await file.readFile('utf8'))
  } finally { await file.close() }
}

function internalOrigin(value) {
  if(typeof value!=='string')return
  const url=new URL(value)
  if(url.protocol!=='http:' || !url.port || url.pathname!=='/' || url.username ||
    url.password || url.search || url.hash)return
  const trusted=(process.env.HECRS_INTERNAL_HTTP_TRUSTED_HOSTS??'').toLowerCase().split(',').map(v=>v.trim())
  if(['127.0.0.1','localhost','[::1]'].includes(url.hostname) ||
    (process.env.HECRS_INTERNAL_HTTP_HOST_ISOLATED==='1' && trusted.includes(url.hostname)))return url.origin
}

async function hostSession(context) {
  const session=context.agent?.session
  const header=session?.header, cwd=header?.cwd
  const child=header?.origin==='subagent'
  const owner=child?header.parentSession:session?.id
  if(!context.profile?.startsWith('dsh/') || !session?.id || !owner || typeof owner!=='string' ||
    context.turn?.[0]!==owner || !isAbsolute(cwd??''))return
  try {
    const root=process.env.HECRS_DSH_BRIEF_ROOT
    if(root && (/[\\/]/.test(owner) || ['.','..'].includes(owner) || resolve(cwd)!==resolve(root,owner)))return
    if(!(await lstat(cwd)).isDirectory())return
    const index=await readJson(join(cwd,'index.json'),512000)
    const access=index.session_access, url=internalOrigin(access?.url)
    if(!url || index.conversation_id!==owner || typeof index.request_id!=='string' ||
      !index.request_id || (context.requestId && context.requestId!==index.request_id) ||
      (index._brief_index && index._brief_index.conversation_id!==owner) ||
      (process.env.HECRS_HUB_URL && internalOrigin(process.env.HECRS_HUB_URL)!==url) ||
      typeof access.token!=='string' || !/^[!-~]{1,256}$/.test(access.token))return
    return {cwd,owner,child,url,token:access.token,requestId:index.request_id}
  } catch { return undefined }
}

export function pageRoot() {
  const path=process.env.TAROT_PLUGIN_DATA_DIR || join(homedir(),'.local','share','dsh-plugin-tarot')
  return resolve(path.startsWith('~/')?join(homedir(),path.slice(2)):path)
}

async function hostDirectory(host,root='.hecrs-results') {
  let dir=host.cwd
  for(const part of [root,digest(host.owner),system]) {
    dir=join(dir,part)
    if(!(await lstat(dir)).isDirectory())throw missing()
  }
  return dir
}

async function verified(host,dir,id) {
  const data=await readJson(join(dir,id+'.json'),maxPageBytes)
  if(data?.owner!==host.owner || data.system!==system)throw missing()
  if(!Object.hasOwn(data,'value') || data.sha256!==digest(data.value) || id!=='rp_'+data.sha256)
    throw Error('RESULT_INVALID')
  return data.value
}

export async function readHostPage(context,kind,id) {
  if(kind!==system || typeof id!=='string' || !pageId.test(id))throw missing()
  const host=await hostSession(context)
  if(!host)throw missing()
  try {
    return await verified(host,await hostDirectory(host),id)
  } catch(error) {
    if(error.message==='RESULT_INVALID')throw error
    throw missing()
  }
}

// Only the operator's pinned Hub may receive business calls. A workspace file
// alone cannot opt an independent installation into network access.
async function broker(context) {
  if(!process.env.HECRS_HUB_URL || typeof context.callId!=='string' || !context.callId)return
  const host=await hostSession(context)
  if(!host)return
  return host
}

async function currentSession(context,host) {
  context.signal?.throwIfAborted()
  const active=await broker(context)
  return active && active.requestId===host.requestId && active.owner===host.owner &&
    active.token===host.token && active.url===host.url && active.child===host.child && active.cwd===host.cwd
}

async function invoke(host,context,operation,payload) {
  if(host.child && !(system==='meihua' && operation==='read' && !payload.timing))return {ok:false,code:'CHILD_READ_ONLY'}
  if(!(await currentSession(context,host)))return {ok:false,code:'RESULT_ACCESS_DENIED'}
  const body=JSON.stringify({plugin:system,operation,payload,call_id:context.callId,
    session_id:host.owner,request_id:host.requestId})
  if(Buffer.byteLength(body)>512000)return {ok:false,code:'INVALID_INPUT'}
  const timeout=AbortSignal.timeout(90000)
  try {
    const response=await fetch(host.url+'/plugins/invoke',{method:'POST',redirect:'error',body,
      headers:{'content-type':'application/json',authorization:'Bearer '+host.token},
      signal:context.signal?AbortSignal.any([timeout,context.signal]):timeout})
    const result=await response.json()
    if(!response.ok || result?.ok!==true)
      return {ok:false,code:result?.code||'PROVIDER_UNAVAILABLE',...(result?.issues?{issues:result.issues}:{})}
    if(!matches(result,payload,operation,host.owner))return {ok:false,code:'RESULT_INVALID'}
    return result
  } catch {
    context.signal?.throwIfAborted()
    return {ok:false,code:'PROVIDER_UNAVAILABLE'}
  }
}

// Hints only. Never infer access or return business records from these files.
// The Hub makes the authoritative reuse, expiry and ownership decisions.
async function previousSession(context) {
  const host=await broker(context)
  if(!host)return
  try { return {host,dir:await hostDirectory(host)} }
  catch(error) {
    if(error.code==='ENOENT')return
    throw missing()
  }
}

// Keep the directory cursor open across batches. Do not choose a cast
// until every page has been verified, including pages after a checkpoint.
async function* receipts(context,host,dir,store=host) {
  let bytes=0, count=0
  for await(const entry of await opendir(dir)) {
    context.signal?.throwIfAborted()
    if(!/^rp_[0-9a-f]{64}\.json$/.test(entry.name))continue
    if(!entry.isFile())throw Error('RESULT_STORAGE_UNSAFE')
    const {size}=await lstat(join(dir,entry.name))
    if(size>maxPageBytes)throw Error('RESULT_TOO_LARGE')
    if(count===batchFiles || bytes+size>maxPageBytes) {
      if(!(await currentSession(context,host)))throw Error('RESULT_ACCESS_DENIED')
      count=0
      bytes=0
    }
    count++
    bytes+=size
    yield await verified(store,dir,entry.name.slice(0,-5))
  }
  if(!(await currentSession(context,host)))throw Error('RESULT_ACCESS_DENIED')
}

async function historyHints(context,{host,dir}) {
  const hints=new Map()
  const text=typeof context.source==='string'?compact(context.source):null
  for await(const value of receipts(context,host,dir))collect(hints,value,host.owner,text)
  if(!hints.size)return []
  // Hub follow-ups are published as local DSH pages, not SQLite operations.
  // Only update timestamps for casts already verified in this host session.
  const local={cwd:pageRoot(),owner:context.profile}
  let pages
  try { pages=await hostDirectory(local,'result-pages') }
  catch(error) { if(error.code!=='ENOENT')throw error }
  if(pages)for await(const value of receipts(context,host,pages,local)) {
    const hint=hints.get(value?.chart_id)
    if(hint && value.conversation_id===host.owner && value.tool==='tarot_read_v1' &&
      value.result?.original_json?.facts?.cast_id===hint.cast_id)
      hint.last_used=Math.max(hint.last_used,lastUse(value))
  }
  return [...hints.values()]
}

// Same whitespace set as Python's Unicode \s.
const compact=text=>text.replace(/[\p{White_Space}\u001c-\u001f]+/gu,'')

// A receipt can contain several interpretations. Reading an old snapshot
// again must not make it more recent or extend the spread's lifetime.
function lastUse(value) {
  const time=v=>typeof v==='number'?v:Date.parse(v)/1000
  const history=value.result?.frontend_json?.interpretation_history
  let latest=0
  if(Array.isArray(history))for(const item of history) {
    if(item?.status==='succeeded')latest=Math.max(latest,time(item.created_at)||0)
  }
  const status=value.result?.original_json?.status
  if(latest || (status && status!=='succeeded'))return latest
  return time(value.created_at)||0
}

function collect(hints,value,owner,text) {
  if(value?.system!==system || value.tool!=='tarot_read_v1')return
  const original=value.result?.original_json, facts=original?.facts, meta=original?.metadata
  const id=facts?.cast_id
  if(typeof id!=='string' || !id || id.length>64 || value.chart_id!==id)return
  if(value.conversation_id!==owner || (meta?.session_id && meta.session_id!==owner) ||
    (meta?.source && meta.source!=='current_conversation'))throw missing()
  const reading=facts.reading, old=hints.get(id)
  const label=v=>typeof v==='string'?v:''
  // Keep the original wording for matching questions. A question that
  // cannot occur in the user's text does not need to cross the Python bridge.
  const question=label(reading?.question)
  const quoted=text===null || text.includes(compact(question).replace(/[？?。]+$/u,''))
  const expires=meta?.cache_expires_at
  // A subsequent interpretation must never restart the original spread's TTL.
  const expiry=expires==null?null:(Date.parse(expires)||0)
  hints.set(id,{cast_id:id,question:(quoted && question)||old?.question||'',
    template_id:label(reading?.template_id)||old?.template_id||'',
    name:label(facts.spread?.name)||old?.name||'',
    parent_cast_id:label(reading?.parent_cast_id)||old?.parent_cast_id||'',
    last_used:Math.max(old?.last_used??0,lastUse(value)),
    expires:old?.expires==null?expiry:Math.min(old.expires,expiry??old.expires)})
}

function matches(result,args,operation,owner) {
  const id=result.chart_id
  return result.system===system && result.tool===operation && result.conversation_id===owner &&
    !!id && result.result?.original_json?.facts?.cast_id===id &&
    (!args.followup_cast_id || id===args.followup_cast_id) && id!==args.parent_cast_id
}

export async function callWithHistory(local,operation,args,context) {
  const reading=operation==='tarot_read_v1'
  const explicit=args.followup_cast_id || args.parent_cast_id
  const history=reading && !explicit && !args.recast_reason?await previousSession(context):null
  const raw=await local(operation,args,context,!!history)
  if(reading && raw?.code==='TAROT_CAST_NOT_FOUND' && explicit) {
    const host=await broker(context)
    if(host)return invoke(host,context,operation,args)
  }
  if(history && raw?.code==='HOST_FOLLOWUP') {
    const hints=await historyHints(context,history)
    // Let the same selector handle local-only, mixed and host-only histories.
    const chosen=raw.cast_id?raw:await local(operation,args,context,hints)
    if(chosen?.code!=='HOST_FOLLOWUP')return chosen
    const id=chosen.cast_id
    if(!id || !hints.some(row=>row.cast_id===id))
      return {ok:false,code:'TAROT_FOLLOWUP_REQUIRED',message:'请确认追问的原牌阵编号。'}
    return invoke(history.host,context,operation,{...args,followup_cast_id:id})
  }
  return raw
}
