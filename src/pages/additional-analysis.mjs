import {saveResult} from './index.mjs'

const fits=(value,limit=24000)=>Buffer.byteLength(JSON.stringify(value))<=limit

// The provider attaches a supplement beside the record, never inside the
// original chart or the two closed Tarot JSONs. A history can contain old
// and new records together. Preserve indexes even when cast IDs repeat.
export function separateAnalysis(system,response) {
  if(system!=='meihua'){
    const {additional_analysis,...original}=response
    // The Python adapter also emits aliases for earlier optimization builds.
    // Only these known aliases are outside the original Liuyao contract.
    if(system==='liuyao' && additional_analysis?.analysis){
      for(const key of ['focus_decision','candidate_comparisons','role_effects','void_break_effects',
        'day_clash_effects','moving_effects','hidden_effects','timing_effects']){
        if(Object.hasOwn(additional_analysis.analysis,key))delete original[key]
      }
    }
    return {original,analysis:additional_analysis}
  }
  const data=response.data
  if(!data)return {original:response}
  if(!Array.isArray(data.results)){
    const {additional_analysis,...record}=data
    return {original:{...response,data:record},analysis:additional_analysis}
  }
  const records=data.results.map(row=>row?.additional_analysis??null)
  if(!records.some(Boolean))return {original:response}
  const results=data.results.map(row=>{
    if(!row)return row
    const {additional_analysis,...record}=row
    return record
  })
  return {original:{...response,data:{...data,results}},analysis:records}
}

// Publish the legacy page first. Optional material must never turn an inline
// response into a directory, displace a directory entry or change a source ID.
export async function appendAnalysis(call,system,page,analysis,{decorate,prepare,basis,source}) {
  let output=page
  try {
    if(analysis && prepare)analysis=prepare(analysis,source)
    if(analysis){
      const history=system==='meihua' && Array.isArray(analysis)
      const extra=history?{additional_analysis_by_result:analysis}:{additional_analysis:analysis}
      const inline={...page,...extra}
      if(fits(inline))output=inline
      else {
        const record_id=await saveResult(call,system,extra)
        const linked={...page,additional_analysis_ref:{record_id,pointer:history?'/additional_analysis_by_result':'/additional_analysis'}}
        if(fits(linked))output=linked
      }
    }
    if(basis){
      const input=basis()
      if(input){
        const annotated={...output,result_meta:{...output.result_meta,input_basis:JSON.parse(JSON.stringify(input))}}
        if(fits(annotated))output=annotated
      }
    }
    if(decorate){
      const annotated=decorate(output,source,analysis)
      if(fits(annotated))output=annotated
    }
  } catch {
    // An optional projection or snapshot failure must not fail a valid cast.
    const warning={...output,additional_analysis_warning:'附加分析未完整展示，原始结果仍可读取。'}
    if(fits(warning))return warning
  }
  return output
}

// A note is never part of the immutable value or a cursor's byte budget.
export function annotateRead(output,source,policy) {
  try {
    const annotate=page=>{
      const note=policy(source,{pointer:page.pointer??''}).auditNote
      return note?{...page,audit_note:note}:page
    }
    const batch=Array.isArray(output.results)
    const annotated=batch?{...output,results:output.results.map(annotate)}:annotate(output)
    if(fits(annotated,batch?24000:16000))return annotated
  } catch { /* Old records can predate the fields used by the notes. */ }
  return output
}
