/** Immutable, owner-scoped result pages. No agent/model or predictive policy. */
import {readHostPage} from '../host-history.mjs'
import {createHash,randomUUID} from 'node:crypto'
import {mkdir,lstat,readFile,writeFile,rename,unlink} from 'node:fs/promises'
import {join,isAbsolute} from 'node:path'
import {readPage,READ_BUDGET} from './read.mjs'
import {landingPage,nodeAt} from './landing.mjs'
export {landingPage}
export {readPage}
export const MULTI_READ_BUDGET=24000
export const digest=value=>createHash('sha256').update(JSON.stringify(value)).digest('hex')
const RECEIPT_SECTIONS={
  answer_scope:{use:'scope_statement',independent_evidence:false,note:'范围声明，不是盘象。'},
  same_ju_charts:{use:'related_matter_directory',independent_evidence:false,note:'同局其他题目的目录，不是本题证据。'},
  classical_references:{use:'supporting_reference',independent_evidence:false,note:'条文与古例是旁证，不是本课的检出事实。'},
}
// Keep annotations outside the saved value so pointers and hashes still address the original receipt.
export function withReceiptSectionUsage(raw,page,pointer=page.pointer??'') {
  if(!page.found)return page
  const section_usage={}
  for(const [base,container] of [['',raw],['/data',raw?.data]]) {
    for(const [key,usage] of Object.entries(RECEIPT_SECTIONS)) {
      const path=base+'/'+key
      if((pointer===path||pointer.startsWith(path+'/')||path.startsWith(pointer+'/'))&&Object.hasOwn(container??{},key))
        section_usage[path]=usage
    }
  }
  return Object.keys(section_usage).length?{...page,section_usage}:page
}
async function directory(call,system) {
  if(!isAbsolute(call.cwd??'')||!call.ownerSessionId||!/^[a-z][a-z0-9_]{0,63}$/.test(system))throw Error('RESULT_ACCESS_DENIED')
  let dir=call.cwd
  const root=await lstat(dir)
  if(!root.isDirectory()||root.isSymbolicLink())throw Error('RESULT_STORAGE_UNSAFE')
  for(const part of ['result-pages',digest(call.ownerSessionId),system]) {
    dir=join(dir,part)
    try{await mkdir(dir,{mode:0o700})}catch(error){if(error.code!=='EEXIST')throw error}
    const stat=await lstat(dir)
    if(!stat.isDirectory()||stat.isSymbolicLink())throw Error('RESULT_STORAGE_UNSAFE')
  }
  return dir
}
export async function saveResult(call,system,value) {
  const dir=await directory(call,system),hash=digest(value),id='rp_'+hash
  const text=JSON.stringify({owner:call.ownerSessionId,system,sha256:hash,value})
  if(Buffer.byteLength(text)>64*1024*1024)throw Error('RESULT_TOO_LARGE')
  const tmp=join(dir,randomUUID()+'.tmp')
  try{await writeFile(tmp,text,{mode:0o600,flag:'wx'});await rename(tmp,join(dir,id+'.json'))}
  finally{await unlink(tmp).catch(error=>{if(error.code!=='ENOENT')throw error})}
  return id
}
export async function loadResult(call,system,id) {
  if(!/^rp_[a-f0-9]{64}$/.test(id??''))throw Error('RESULT_NOT_FOUND')
  const path=join(await directory(call,system),id+'.json')
  let data
  try {
    const stat=await lstat(path)
    if(!stat.isFile()||stat.isSymbolicLink()||stat.size>64*1024*1024)throw Error('unsafe')
    data=JSON.parse(await readFile(path,'utf8'))
  } catch(error) {
    // A damaged, inaccessible or unsafe local file must never trigger fallback.
    if(error.code==='ENOENT')return readHostPage(call,system,id)
    throw Error('RESULT_NOT_FOUND')
  }
  if(data.owner!==call.ownerSessionId||data.system!==system||data.sha256!==digest(data.value)||id!=='rp_'+data.sha256)throw Error('RESULT_INVALID')
  return data.value
}
function sameJuSummary(charts,statement) {
  const newest=charts.map(chart=>({
    chart,time:Date.parse(chart.cast_at),
    submillis:Number('0.'+(chart.cast_at?.match(/:\d{2}\.\d{3}(\d+)/)?.[1]??'')),
  })).sort((a,b)=>b.time-a.time||b.submillis-a.submillis).slice(0,8).map(row=>row.chart)
  const summarize=count=>{
    const omitted=charts.length-count
    return {same_ju_charts:newest.slice(0,count),
      same_ju_statement:omitted?`${statement}另有 ${omitted} 张同局盘未列。`:statement}
  }
  let count=newest.length,summary=summarize(count)
  while(count>0&&Buffer.byteLength(JSON.stringify(summary))>4000)summary=summarize(--count)
  return summary
}
export async function publishResult(call,system,value,{modelValue=value,convention,inputBasis,pagePolicy=()=>({}),inlineAllowance=0}={}) {
  if(value?.ok===false)return value
  let sameJuFields={}
  if(system==='qimen'&&Array.isArray(value.same_ju_charts)) {
    const {same_ju_charts,same_ju_statement,...record}=value
    sameJuFields=sameJuSummary(same_ju_charts,same_ju_statement)
    // Keep response-only same-ju guidance outside the pageable snapshot.
    if(modelValue===value)modelValue=record
    value=record
  }
  const id=await saveResult(call,system,value)
  const source={record_id:id,sha256:digest(value),kind:'immutable_tool_result'}
  const clockRows=system==='meihua'?(modelValue.data?.results??[modelValue.data])
    .filter(row=>row?.input?.time_facts).map(row=>({cast_id:row.cast_id,time_facts:row.input.time_facts})):[]
  const common={schema:'hecrs.professional-result.v1',sources:[clockRows.length?{record_id:id,kind:source.kind}:source],source_record:id,
    field_status:{record:'calculated',interpretation:'not_evaluated'},
    convention:convention??'Provider conventions retained in the original record; no cross-system conversion.',
    ...(inputBasis?{input_basis:inputBasis}:{})}
  const scope=system==='meihua'?value.data:value
  const matterFields=scope?.answer_scope?{answer_scope:scope.answer_scope,
    ...(scope.presentation_scope?{presentation_scope:scope.presentation_scope,
      presentation_statement:scope.presentation_statement}:{})}:{}
  const complete={...modelValue,...matterFields,...sameJuFields,system:modelValue.system??system,
    result_meta:{...common,coverage:{exhaustive:digest(value)===digest(modelValue),scope:'this_tool_response_only',
      representation:digest(value)===digest(modelValue)?'complete_result':'selected_fields',source_available:true}}}
  // Only the controller's compact web supplement requests this bounded extra
  // inline space. Existing result/read budgets and rollback keep 24KB.
  const inlineBudget=24000+Math.max(0,Math.min(6000,Number.isSafeInteger(inlineAllowance)?inlineAllowance:0))
  if(Buffer.byteLength(JSON.stringify(complete))<=inlineBudget)return complete
  // A derived reference cannot be read back from the immutable source. Reserve
  // its actual bytes before building the directory, as for the other wrapper fields.
  const wrapper={ok:true,system,source_record:id,result_meta:common,...matterFields,...sameJuFields,
    ...(system==='liuren'&&value.liuren_core_summary?{liuren_core_summary:value.liuren_core_summary}:{}),
    ...(['liuren','qimen'].includes(system)&&modelValue!==value&&modelValue.classical_references
      ?{classical_references:modelValue.classical_references}:{}),
    read_instruction:`使用${system}__result_read的pointers一次读取所需成员；仅coverage.inlined列出的成员已完整返回，未列全目录用单pointer/cursor续读。`}
  if(clockRows.length){
    // Derived time facts have no raw JSON pointer. Keep the chart id alongside
    // each clock and leave source reads bound to the original immutable value.
    const landing={records:[],omitted:clockRows.length}
    const coverage={exhaustive:false,representation:'selected_fields',scope:'meihua_cast_clocks'}
    const page={...wrapper,landing,coverage,read_instruction:'按 message_id 和 cast_id 调用 meihua__read 读单盘；存档原值可用 meihua__result_read 按路径读取。'}
    for(const row of clockRows){
      if(Buffer.byteLength(JSON.stringify(page))+Buffer.byteLength(JSON.stringify(row))+1>inlineBudget)break
      landing.records.push(row)
      landing.omitted--
    }
    return page
  }
  // Reserve the actual transport wrapper, including top-level coverage.
  const {fitInline, ...policy}=pagePolicy(value,{})
  function firstPage(source,model) {
    let budget=24000-Buffer.byteLength(JSON.stringify(wrapper))-512
    for(;;) {
      const landing=landingPage(source,{modelValue:model,...policy},budget)
      const output={...wrapper,landing,coverage:landing.coverage}
      const excess=Buffer.byteLength(JSON.stringify(output))-24000
      if(excess<=0)return output
      budget-=excess
      if(budget<512)throw Error('RESULT_PRESENTATION_TOO_LARGE')
    }
  }
  const page=firstPage(value,modelValue)
  if(fitInline) {
    // A plug may reserve existing first-page facts and defer its added fields.
    // The immutable source and the read API always retain the complete record.
    const result_meta={...common,coverage:{exhaustive:false,scope:'this_tool_response_only',
      representation:'selected_fields',source_available:true}}
    const wrap=model=>({...model,system:model.system??system,result_meta})
    const fits=model=>Buffer.byteLength(JSON.stringify(wrap(model)))<=inlineBudget
    const selected=fitInline({value,modelValue,fits,page,firstPage})
    if(selected && fits(selected))return wrap(selected)
  }
  return page
}
export async function readResult(call,system,args,{pagePolicy=()=>({}),readProject=value=>value,sourceView=value=>value}={}) {
  if(!args||typeof args!=='object'||Array.isArray(args)
    ||Object.keys(args).some(key=>!['record_id','pointer','pointers','cursor','limit','selection'].includes(key)))throw Error('invalid_read')
  if(Object.hasOwn(args,'pointers')) {
    if(!Array.isArray(args.pointers)||args.pointers.length<1||args.pointers.length>6||args.pointers.some(pointer=>typeof pointer!=='string')
      ||['pointer','cursor','limit','selection'].some(key=>Object.hasOwn(args,key)))throw Error('invalid_read')
    for(const pointer of args.pointers)nodeAt({},pointer)
  }
  const stored=await loadResult(call,system,args.record_id)
  const raw=sourceView(stored)
  // A corrected view has its own immutable identity, for single and multi-pointer reads alike.
  const sourceRecord=raw===stored?args.record_id:await saveResult(call,system,raw)
  if(Object.hasOwn(args,'pointers')) {
    const output={ok:true,system,source_record:sourceRecord,source_sha256:digest(raw),
      source_state:'immutable_response_snapshot',results:[]}
    const pages=args.pointers.map(pointer=>{
      const node=nodeAt(raw,pointer),policy=pagePolicy(raw,{pointer})
      const complete=withReceiptSectionUsage(raw,readProject({...node,...(node.found?{coverage:{exhaustive:true}}:{}),
        ...(policy.auditNote?{audit_note:policy.auditNote}:{})}),pointer)
      return {complete,policy,cost:Buffer.byteLength(JSON.stringify(complete))}
    })
    // Preserve complete nodes whenever all requested values fit together,
    // regardless of their order or the later fair-share landing allowance.
    if(pages.every(page=>!page.policy.directoryOnly)
      &&Buffer.byteLength(JSON.stringify(output))+pages.reduce((n,page)=>n+page.cost,0)+pages.length-1<=MULTI_READ_BUDGET)
      return {...output,results:pages.map(page=>page.complete)}
    for(let i=0;i<args.pointers.length;i++) {
      const pointer=args.pointers[i],policy=pagePolicy(raw,{pointer}),node=nodeAt(raw,pointer)
      const remaining=args.pointers.length-i
      const budget=Math.floor((MULTI_READ_BUDGET-Buffer.byteLength(JSON.stringify(output))-remaining)/remaining)
      if(budget<1024)throw Error('invalid_read_budget')
      const annotate=page=>withReceiptSectionUsage(raw,readProject(page),pointer)
      const complete=annotate(node.found?{...node,coverage:{exhaustive:true}}:node)
      let pageBudget=budget-(policy.auditNote?Buffer.byteLength(JSON.stringify(policy.auditNote))+20:0)
      let page
      for(;;){
        page=!policy.directoryOnly&&Buffer.byteLength(JSON.stringify(complete))<=pageBudget?complete:
          annotate(landingPage(raw,{pointer,...policy,firstFragment:false},pageBudget))
        if(policy.auditNote)page={...page,audit_note:policy.auditNote}
        const excess=Buffer.byteLength(JSON.stringify(page))-budget
        if(excess<=0)break
        pageBudget-=excess
        if(pageBudget<1024)throw Error('invalid_read_budget')
      }
      output.results.push(page)
    }
    // Fair shares first keep later values complete; only then does the budget
    // left over give an oversized string landing its first fragment (R8).
    for(let i=0;i<args.pointers.length;i++) {
      const pointer=args.pointers[i],page=output.results[i],node=nodeAt(raw,pointer),policy=pagePolicy(raw,{pointer})
      if(page.coverage?.representation!=='landing'||!node.found||typeof node.value!=='string')continue
      const spare=MULTI_READ_BUDGET-Buffer.byteLength(JSON.stringify(output))
      const note=policy.auditNote?Buffer.byteLength(JSON.stringify(policy.auditNote))+20:0
      const pageBudget=Buffer.byteLength(JSON.stringify(page))+spare-note
      if(spare<=0||pageBudget<1024)continue
      let widened=withReceiptSectionUsage(raw,readProject(landingPage(raw,{pointer,...policy},pageBudget)),pointer)
      if(policy.auditNote)widened={...widened,audit_note:policy.auditNote}
      const results=output.results.map((row,j)=>j===i?widened:row)
      if(Buffer.byteLength(JSON.stringify({...output,results}))<=MULTI_READ_BUDGET)output.results=results
    }
    return output
  }
  const {record_id,...options}=args
  const policy=pagePolicy(raw,options)
  const common={ok:true,system,source_record:sourceRecord,source_sha256:digest(raw),
    field_status:{page:'calculated',current_input_revision:'not_evaluated'},
    source_state:'immutable_response_snapshot',
    ...(policy.auditNote?{audit_note:policy.auditNote}:{}),
    scope:'只回读当时响应，不重新验证当前档案。资料更正后应取得新计算，历史记录不能自动替代当前结果。'}
  // Merging two nonempty JSON objects costs their combined bytes minus one.
  // Reserve the wrapper before paging, for legacy reads as well as selection.
  let available=READ_BUDGET-Buffer.byteLength(JSON.stringify(common))+1
  for(;;){
    const output=withReceiptSectionUsage(raw,readProject({...common,...readPage(raw,options,available,policy)}),options.pointer??'')
    const excess=Buffer.byteLength(JSON.stringify(output))-READ_BUDGET
    if(excess<=0)return output
    available-=excess
  }
}
export const READ_SCHEMA={type:'object',additionalProperties:false,required:['record_id'],properties:{
  record_id:{type:'string',pattern:'^rp_[a-f0-9]{64}$'},
  pointers:{type:'array',minItems:1,maxItems:6,items:{type:'string',maxLength:8192},description:'一次读1–6个pointer，共享24KB预算；不可与pointer/cursor/limit/selection并用，过大节点返回landing。'},pointer:{type:'string',maxLength:8192},
  cursor:{type:'integer',minimum:0,description:'字符串按Unicode码点、目录按成员续读；selection仅可与默认0并用。'},
  limit:{type:'integer',minimum:1,maximum:32,description:'仅限制目录条数，默认16；不限制字符串字数。selection仅可与默认16并用。'},
  selection:{description:'仅适用于pointer指定的保存字符串。零基Unicode码点右开范围（不是UTF-16或字形）；literal严格匹配且不归一空白/大小写/标点；重复时用零基occurrence。last_delimited只按显式delimiter字符集合选末个已终止段，可跳过开头Unicode空白并保留内部原文，不代表语义句读。超16KB须缩小范围，不截断。',
    oneOf:[
      {type:'object',additionalProperties:false,required:['kind','start','end'],properties:{kind:{const:'range'},start:{type:'integer',minimum:0,maximum:Number.MAX_SAFE_INTEGER},end:{type:'integer',minimum:0,maximum:Number.MAX_SAFE_INTEGER}}},
      {type:'object',additionalProperties:false,required:['kind','text'],properties:{kind:{const:'literal'},text:{type:'string',minLength:1},occurrence:{type:'integer',minimum:0,maximum:Number.MAX_SAFE_INTEGER}}},
      {type:'object',additionalProperties:false,required:['kind','delimiters'],properties:{kind:{const:'last_delimited'},delimiters:{type:'string',minLength:1,maxLength:32,description:'终止字符集合，如。！？；按单个Unicode码点判定，不解析正则或语义句子。'}}}
    ]}}}
