/** Bounded whole-member presentation; every digest binds an original node. */
import {createHash} from 'node:crypto'
import {hash,readPage,READ_BUDGET} from './read.mjs'
const bytes=value=>Buffer.byteLength(JSON.stringify(value))
const container=value=>value!==null&&typeof value==='object'
const ptr=(base,key)=>base+'/'+String(key).replaceAll('~','~0').replaceAll('/','~1')
export function nodeAt(root,pointer='',internal=false) {
  if(typeof pointer!=='string'||!internal&&pointer.length>8192||(pointer&&!pointer.startsWith('/'))||/~(?:[^01]|$)/.test(pointer))throw Error('invalid_read')
  let value=root
  for(const token of pointer.split('/').slice(1)) {
    const key=token.replaceAll('~1','/').replaceAll('~0','~')
    if(!container(value)||!Object.hasOwn(value,key)||Array.isArray(value)&&!/^(0|[1-9][0-9]*)$/.test(key))return {found:false,pointer}
    value=value[key]
  }
  return {found:true,pointer,value,sha256:hash(value)}
}
export function landingPage(raw,{pointer='',modelValue=raw,hiddenPaths=[],firstFragment=true}={},budget=24000) {
  const node=nodeAt(raw,pointer)
  if(!node.found)return bytes(node)<=budget?node:{found:false,code:'read_response_too_large',pointer_sha256:hash(pointer)}
  // An explicit read inside a reserved subtree is an audit read, never hidden.
  hiddenPaths=hiddenPaths.filter(path=>pointer!==path&&!pointer.startsWith(path+'/'))
  const hidden=path=>hiddenPaths.some(p=>path===p||path.startsWith(p+'/'))
  const mixed=path=>hiddenPaths.some(p=>p.startsWith(path+'/'))
  const visible=nodeAt(modelValue,pointer)
  // Rebuilt views have no original-node locators. Keep the legacy directory:
  // no projected bytes are ever labelled with an original-node digest.
  const metadataDirectory=path=>raw?.data?.result?.presentation?.schema_version==='bazi.dialogue_view_presentation.v1'
    && ['/data/result/presentation','/data/result/payload/reading_layout'].includes(path)
  const rebuilt=(value,base)=>{
    if(metadataDirectory(base))return false
    const stored=nodeAt(raw,base,true)
    if(!stored.found)return true
    if(!container(value))return JSON.stringify(value)!==JSON.stringify(stored.value)
    if(!container(stored.value)||Array.isArray(value)!==Array.isArray(stored.value))return true
    return Object.keys(value).some(key=>rebuilt(value[key],ptr(base,key)))
  }
  if(visible.found&&rebuilt(visible.value,pointer))
    return readPage(raw,{pointer},Math.min(budget,READ_BUDGET),{directoryOnly:true})
  // One locator lookup per member; visible and original sizes computed once.
  const members=(value,base)=>{
    if(!container(value))return []
    const out=[]
    for(const key of Array.isArray(value)?Object.keys(value):Object.keys(value).sort()){
      const path=ptr(base,key)
      if(hidden(path))continue
      const original=nodeAt(raw,path,true)
      if(!original.found)continue
      const visibleBytes=bytes(value[key])
      out.push({key,pointer:path,value:value[key],sha256:original.sha256,json_bytes:bytes(original.value),visible_bytes:visibleBytes,
        whole:!mixed(path)&&hash(value[key])===original.sha256})
    }
    return out
  }
  let value=visible.found?visible.value:undefined,base=pointer,candidates=[]
  // Descend only through a container carrying >=75% of visible child bytes.
  // Preserve its siblings as candidates, rather than losing envelope metadata.
  for(let depth=0;depth<64;depth++) {
    const rows=members(value,base),ranked=[...rows].sort((a,b)=>b.visible_bytes-a.visible_bytes||a.pointer.localeCompare(b.pointer))
    const largest=ranked[0],total=rows.reduce((n,row)=>n+row.visible_bytes,0)
    if(!largest||!container(largest.value)||largest.visible_bytes<total*.75
      ||bytes([...new Set([...candidates,...rows].map(row=>row.pointer.slice(0,row.pointer.lastIndexOf('/'))))])>1024) {candidates.push(...rows);break}
    candidates.push(...rows.filter(row=>row!==largest));base=largest.pointer;value=largest.value
    if(depth===63)candidates.push(largest)
  }
  if(!container(value)&&candidates.length===0&&!hidden(pointer)&&visible.found)
    candidates=[{pointer,value,sha256:node.sha256,json_bytes:bytes(node.value),visible_bytes:bytes(value),whole:!mixed(pointer)&&hash(value)===node.sha256}]
  const describe=row=>({pointer:row.pointer,sha256:row.sha256,json_bytes:row.json_bytes,
    ...(metadataDirectory(row.pointer)&&hash(row.value)!==row.sha256?{
      representation:'original_node_directory',projection_returned:false,
      projection_sha256:hash(row.value),projection_json_bytes:bytes(row.value)}:{}),
    ...(container(row.value)?{members:members(metadataDirectory(row.pointer)?nodeAt(raw,row.pointer,true).value:row.value,row.pointer).map(child=>({key:child.key,pointer:child.pointer,
      sha256:child.sha256,json_bytes:child.json_bytes}))}:{})})
  const inlined=[],notInlined=[]
  const parent=path=>path.slice(0,path.lastIndexOf('/'))
  const levels=[...new Set(candidates.map(row=>parent(row.pointer)))].sort()
  const result={found:true,pointer,sha256:node.sha256,landing_pointer:base,landing_sha256:nodeAt(raw,base,true).sha256,
    inlined,not_inlined:notInlined,coverage:{exhaustive:false,representation:'landing',inlined:[],not_inlined:[],
      scope:'landing_frontier_members',total_members:candidates.length,omitted:candidates.length,omitted_levels:[],preview_omitted:0}}
  // O(candidates); called a constant number of times, never per member.
  const sync=()=>{
    const represented=new Set([...inlined,...notInlined].map(row=>row.pointer))
    const omittedByLevel=new Map()
    let omitted=0
    for(const row of candidates)if(!represented.has(row.pointer)){
      omitted++;const level=parent(row.pointer);omittedByLevel.set(level,(omittedByLevel.get(level)??0)+1)
    }
    result.coverage.inlined=inlined.map(row=>row.pointer)
    result.coverage.not_inlined=notInlined.map(row=>row.pointer)
    result.coverage.omitted=omitted
    result.coverage.preview_omitted=notInlined.reduce((n,row)=>n+(row.members_omitted??0),0)
    result.coverage.omitted_levels=levels.map(pointer=>({pointer,cursor:0,omitted:omittedByLevel.get(pointer)??0})).filter(row=>row.omitted)
    result.directory_omitted=omitted
    if(omitted)result.directory_reference={pointer:result.coverage.omitted_levels[0].pointer,cursor:0}
    else delete result.directory_reference
  }
  sync()
  const full=row=>({pointer:row.pointer,sha256:row.sha256,json_bytes:row.json_bytes,value:row.value})
  const sort=(a,b)=>a.json_bytes-b.json_bytes||a.pointer.localeCompare(b.pointer)
  const envelope=path=>path.split('/').some(key=>['artifact_ref','participant_sources','presentation','meta',
    'calendar_context','model_contract','input_provenance','raw_reference','observation','coverage'].includes(key))
  const contentSet=new Set(candidates.filter(row=>(parent(row.pointer)===base||container(row.value))&&!envelope(row.pointer)))
  const content=[...contentSet].sort(sort)
  const scalarIds=candidates.filter(row=>!contentSet.has(row)&&!container(row.value)&&!envelope(row.pointer)).sort(sort)
  const scalarSet=new Set(scalarIds)
  const metadata=candidates.filter(row=>!contentSet.has(row)&&!scalarSet.has(row)).sort(sort)
  // Fixed headroom is independent of budget and directory width. Reserve a
  // small, fixed scalar allowance for ancestor ids before content; directory
  // previews and envelope metadata can never consume content space.
  const reserve=bytes(result)+1024
  let used=0
  const costs=new Map()
  const cost=row=>{if(!costs.has(row))costs.set(row,bytes(full(row))+bytes(row.pointer)+2);return costs.get(row)}
  const byCost=(a,b)=>cost(a)-cost(b)||a.pointer.localeCompare(b.pointer)
  const ids=[]
  let idBytes=0
  for(const row of scalarIds){if(!row.whole||idBytes+cost(row)>512)break;ids.push(row);idBytes+=cost(row)}
  const selected=[],selectedSet=new Set()
  const take=row=>{selected.push(row);selectedSet.add(row);used+=cost(row)}
  for(const row of ids){if(reserve+used+cost(row)>budget)break;take(row)}
  if(selected.length===ids.length){
    // Content first, smallest first (a 128-byte summary precedes a large
    // sibling), skipping members that do not fit instead of stopping. In
    // ascending cost order a skipped member means every later one is at least
    // as large, so content selection stays monotone in the budget. Envelope
    // metadata then fills what content left; it is optional detail and is the
    // only part that a larger budget can displace.
    const idSet=new Set(ids)
    for(const tier of [[...content,...scalarIds.filter(row=>!idSet.has(row))].sort(byCost),[...metadata].sort(byCost)])
      for(const row of tier){
        if(!row.whole||reserve+used+cost(row)>budget)continue
        take(row)
      }
  }
  selected.sort((a,b)=>Number(!contentSet.has(a))-Number(!contentSet.has(b))||sort(a,b))
  inlined.push(...selected.map(full));sync()
  // The directory is optional detail after stable whole-value selection.
  // Omitted counts and the exact original directory levels live in coverage.
  // Linear: sizes are accounted incrementally with an upper bound (counters
  // only shrink except preview_omitted, whose digits are counted, and the
  // directory_reference, whose largest possible pointer is reserved once).
  const digits=n=>String(n).length
  const levelSlack=Math.max(0,...levels.map(level=>bytes(level)))+32
  let size=bytes(result)+levelSlack,previewOmitted=0
  for(const row of [...candidates.filter(row=>contentSet.has(row)),...scalarIds,...metadata]){
    if(selectedSet.has(row))continue
    const rowCost=extra=>extra+1+bytes(row.pointer)+1
    // Cheapest possible description first; avoid listing members we cannot show.
    if(size+rowCost(bytes({pointer:row.pointer,sha256:row.sha256,json_bytes:row.json_bytes}))>budget)continue
    const description=describe(row)
    let addedPreview=0
    if(description.members?.length){
      const listed=description.members,total=listed.length,memberBytes=listed.map(bytes)
      description.preview_total_members=total
      description.members_omitted=0
      const shell=keep=>bytes({...description,members:[],members_omitted:total-keep,
        ...(keep<total?{directory_reference:{pointer:row.pointer,cursor:0}}:{})})
      const fits=(keep,listedBytes)=>size+rowCost(shell(keep)+listedBytes+Math.max(0,keep-1))
        +digits(previewOmitted+total-keep)-digits(previewOmitted)<=budget
      let keep=total,listedBytes=memberBytes.reduce((n,b)=>n+b,0)
      while(keep>0&&!fits(keep,listedBytes)){keep--;listedBytes-=memberBytes[keep]}
      if(keep<total){
        description.members=listed.slice(0,keep)
        description.members_omitted=total-keep
        description.directory_reference={pointer:row.pointer,cursor:0}
      }
      if(!fits(keep,listedBytes))continue
      addedPreview=total-keep
    }else if(size+rowCost(bytes(description))>budget)continue
    notInlined.push(description)
    size+=rowCost(bytes(description))+digits(previewOmitted+addedPreview)-digits(previewOmitted)
    previewOmitted+=addedPreview
  }
  sync()
  // The estimate is an upper bound; this exact check never loops in practice.
  while(bytes(result)>budget&&notInlined.length){notInlined.pop();sync()}
  // Already inlined envelope scalars must not hide the only remaining string.
  const pendingContent=candidates.filter(row=>!selectedSet.has(row)&&!envelope(row.pointer))
  const lone=pendingContent.length===1&&typeof pendingContent[0].value==='string'&&pendingContent[0].whole?pendingContent[0]:null
  const loneDescription=firstFragment&&lone&&notInlined.find(row=>row.pointer===lone.pointer)
  if(loneDescription){
    const chars=Array.from(lone.value)
    const attach=k=>{
      const chunk=chars.slice(0,k).join('')
      loneDescription.first_fragment={value:chunk,source_start:0,source_end:k,total_codepoints:chars.length,
        next_cursor:k<chars.length?k:null,selected_text_sha256:createHash('sha256').update(chunk,'utf8').digest('hex'),
        coordinate_convention:'unicode_codepoints_zero_based_half_open'}
    }
    let low=0,high=chars.length
    while(low<high){
      const mid=Math.ceil((low+high)/2)
      attach(mid)
      if(bytes(result)<=budget)low=mid
      else high=mid-1
    }
    if(low>0)attach(low)
    else delete loneDescription.first_fragment
  }
  if(bytes(result)>budget)return {found:true,pointer_sha256:hash(pointer),sha256:node.sha256,ok:false,
    code:'read_response_too_large',coverage:{exhaustive:false,representation:'landing',inlined:[],not_inlined:[],
      omitted:candidates.length,directory_reference:{pointer_sha256:hash(pointer),cursor:0}}}
  return result
}
