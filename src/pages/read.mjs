import {createHash} from 'node:crypto'
export const encoded=value=>JSON.stringify(value)
export const hash=value=>createHash('sha256').update(encoded(value)).digest('hex')
const bytes=value=>Buffer.byteLength(encoded(value),'utf8')
const ptr=(root,key)=>root+'/'+String(key).replaceAll('~','~0').replaceAll('/','~1')
export const READ_BUDGET=16000
const object=value=>value!==null&&typeof value==='object'&&!Array.isArray(value)
const onlyKeys=(value,keys)=>Object.keys(value).every(key=>keys.includes(key))
export const selectionFailure=(code,details={})=>({ok:false,code,...details,
  narrow:['缩小range范围或literal文本；重复文本用零基occurrence明确选择。'],
  read_scope:'saved_pointer_value_only',coverage:{exhaustive:false,scope:'saved_pointer_value_only'}})
function boundedFailure(pointer,sha256,failure,budget,found=true) {
  const result={found,pointer,...(sha256?{sha256}:{}),...failure}
  // A valid JSON pointer may itself occupy more than the response budget.
  // Retain its digest binding, but do not repeat that locator in an error.
  if(bytes(result)>budget)delete result.pointer
  return result
}
const readFailure=(pointer,sha256,budget,found=true)=>boundedFailure(pointer,sha256,
  {ok:false,code:'read_response_too_large',limit_bytes:READ_BUDGET,
    narrow:['本次定位符或单个目录成员超出读取响应预算；请使用较短pointer或读取其他可用成员。'],
    read_scope:'saved_pointer_value_only',coverage:{exhaustive:false,scope:'saved_pointer_value_only'}},budget,found)

function selectedRange(chars,selection,budget) {
  if(!object(selection))throw Error('invalid_selection')
  if(selection.kind==='range') {
    const {start,end}=selection
    if(!onlyKeys(selection,['kind','start','end'])||!Number.isSafeInteger(start)||!Number.isSafeInteger(end)
      ||start<0||end<start||end>chars.length)throw Error('invalid_selection')
    return {start,end}
  }
  if(selection.kind==='literal') {
    const {text,occurrence}=selection
    if(!onlyKeys(selection,['kind','text','occurrence'])||typeof text!=='string'||!text.length
      ||occurrence!==undefined&&(!Number.isSafeInteger(occurrence)||occurrence<0))throw Error('invalid_selection')
    // An exact match must return this entire JSON string value. Its encoded
    // bytes are a lower bound, before any locator/metadata or source matching.
    const minimum=bytes(text)
    if(minimum>budget)return selectionFailure('selection_too_large',{
      minimum_bytes:minimum,limit_bytes:budget,budget_basis:'json_encoded_literal_only'})
    // KMP over raw codepoints is O(source + literal), including overlaps and
    // long repeated prefixes. Do not normalize whitespace, case or Unicode.
    const needle=Array.from(text),prefix=new Uint32Array(needle.length),candidates=[]
    for(let i=1,matched=0;i<needle.length;i++) {
      while(matched>0&&needle[i]!==needle[matched])matched=prefix[matched-1]
      if(needle[i]===needle[matched])matched++
      prefix[i]=matched
    }
    let count=0,chosen,matched=0
    for(let i=0;i<chars.length;i++) {
      while(matched>0&&chars[i]!==needle[matched])matched=prefix[matched-1]
      if(chars[i]===needle[matched])matched++
      if(matched!==needle.length)continue
      const match={start:i-needle.length+1,end:i+1}
      // The caller already chose one occurrence; later matches are irrelevant.
      if(count===occurrence)return match
      if(count===0)chosen=match
      if(candidates.length<8)candidates.push({occurrence:count,...match})
      count++;matched=prefix[matched-1]
    }
    if(!count)return selectionFailure('selection_not_found')
    if(occurrence===undefined&&count>1)return selectionFailure('selection_ambiguous',{match_count:count,candidates})
    if(occurrence!==undefined)throw Error('invalid_occurrence')
    return chosen
  }
  if(selection.kind==='last_delimited') {
    if(!onlyKeys(selection,['kind','delimiters'])||typeof selection.delimiters!=='string'
      ||!selection.delimiters.length||Array.from(selection.delimiters).length>32)throw Error('invalid_selection')
    const delimiters=new Set(Array.from(selection.delimiters))
    let previous=0,last
    for(let i=0;i<chars.length;i++)if(delimiters.has(chars[i])) {
      let start=previous
      while(start<i&&/^\p{White_Space}$/u.test(chars[start]))start++
      last={start,end:i+1};previous=i+1
    }
    if(!last)return selectionFailure('selection_not_found')
    return {...last,segmentation_basis:'declared_delimiter_codepoints_only',delimiters:selection.delimiters,
      unterminated_tail:chars.slice(last.end).some(char=>!/^\p{White_Space}$/u.test(char)),
      unterminated_tail_start:last.end}
  }
  throw Error('invalid_selection')
}

function stringPage(value,pointer,sha256,cursor,selection,budget) {
  const chars=Array.from(value),total=chars.length
  if(cursor>total)throw Error('invalid_cursor')
  let selected
  if(selection!==undefined) {
    selected=selectedRange(chars,selection,budget)
    if(selected.ok===false)return boundedFailure(pointer,sha256,selected,budget)
  }else {
    let end=cursor,used=2
    while(end<total&&used+bytes(chars[end])-2<budget){used+=bytes(chars[end])-2;end++}
    selected={start:cursor,end}
  }
  const {start,end,...details}=selected
  const build=stop=>{
    const chunk=chars.slice(start,stop).join('')
    return {found:true,pointer,sha256,value:chunk,cursor:start,next_cursor:stop<total?stop:null,
    source_start:start,source_end:stop,total_codepoints:total,selected_codepoints:stop-start,
    selected_text_sha256:createHash('sha256').update(chunk,'utf8').digest('hex'),
    sha256_algorithm:'sha256(JSON.stringify(pointer_value).utf8)',
    selected_text_sha256_algorithm:'sha256(selected_text.utf8)',
    coordinate_convention:'unicode_codepoints_zero_based_half_open',reached_source_end:stop===total,
    read_scope:'saved_pointer_value_only',...details,
    coverage:{exhaustive:start===0&&stop===total,representation:start===0&&stop===total?'complete_string':'string_fragment',
      scope:'saved_pointer_value_only'}}
  }
  let page=build(end)
  if(bytes(page)<=budget)return page
  if(selection!==undefined)return boundedFailure(pointer,sha256,
    selectionFailure('selection_too_large',{actual_bytes:bytes(page),limit_bytes:budget}),budget)
  // Legacy cursors still count codepoints. Fit the entire page, including
  // coordinates/hashes/locator, rather than fitting only its string value.
  let low=start,high=end
  while(low<high) {
    const mid=Math.ceil((low+high)/2)
    if(bytes(build(mid))<=budget)low=mid
    else high=mid-1
  }
  page=build(low)
  if(bytes(page)>budget||low===start&&start<total)return readFailure(pointer,sha256,budget)
  return page
}

// availableBudget is an internal transport allowance after the readResult
// envelope is reserved; it is never accepted in tool/model arguments.
// directoryOnly is an internal, package opt-in presentation policy. Values and
// directory coordinates/hashes always refer to the original saved record.
export function readPage(root,options={},availableBudget=READ_BUDGET,{directoryOnly=false}={}) {
  if(!Number.isSafeInteger(availableBudget)||availableBudget<1024||availableBudget>READ_BUDGET)throw Error('invalid_read_budget')
  if(!object(options)||!onlyKeys(options,['pointer','cursor','limit','selection']))throw Error('invalid_read')
  const {pointer='',cursor=0,limit=16,selection}=options
  if(typeof pointer!=='string'||pointer.length>8192||(pointer&&!pointer.startsWith('/'))||/~(?:[^01]|$)/.test(pointer)
    ||!Number.isSafeInteger(cursor)||cursor<0||!Number.isInteger(limit)||limit<1||limit>32)throw Error('invalid_read')
  if(Object.hasOwn(options,'selection')&&selection===undefined)throw Error('invalid_selection')
  if(selection!==undefined&&(cursor!==0||limit!==16))throw Error('selection_mixed')
  let value=root
  for(const part of pointer.split('/').slice(1)) {
    const key=part.replaceAll('~1','/').replaceAll('~0','~')
    if(value===null||typeof value!=='object'||!Object.hasOwn(value,key)
      ||Array.isArray(value)&&!/^(0|[1-9][0-9]*)$/.test(key)) {
      const missing={found:false,pointer}
      return bytes(missing)<=availableBudget?missing:readFailure(pointer,undefined,availableBudget,false)
    }
    value=value[key]
  }
  const sha256=hash(value),budget=availableBudget
  if(typeof value==='string')return stringPage(value,pointer,sha256,cursor,selection,budget)
  if(selection!==undefined)throw Error('selection_requires_string')
  const complete={found:true,pointer,sha256,value,coverage:{exhaustive:true}}
  if(!directoryOnly&&cursor===0&&bytes(complete)<=budget)return complete
  if(cursor===0&&(!value||typeof value!=='object'))return readFailure(pointer,sha256,budget)
  if(!value||typeof value!=='object')throw Error('cursor_not_applicable')
  const keys=Array.isArray(value)?value.map((_,i)=>i):Object.keys(value).sort()
  if(cursor>keys.length)throw Error('invalid_cursor')
  let end=cursor,entries=[]
  const directory=()=>({found:true,pointer,sha256,cursor,next_cursor:end<keys.length?end:null,total_members:keys.length,
    entries,...(directoryOnly?{read_scope:'saved_pointer_value_only'}:{}),
    coverage:{exhaustive:false,representation:'directory',...(directoryOnly?{scope:'saved_pointer_value_only'}:{}),note:'目录不是已读事实，按实际pointer和游标续读。'}})
  while(end<keys.length&&entries.length<limit) {
    const key=keys[end],entry={key,pointer:ptr(pointer,key),sha256:hash(value[key]),json_bytes:bytes(value[key])}
    entries.push(entry);end++
    if(bytes(directory())>budget){entries.pop();end--;break}
  }
  const page=directory()
  return bytes(page)>budget||!entries.length&&end<keys.length?readFailure(pointer,sha256,budget):page
}
