import {readingText} from './private-data.mjs'
// Reject ambiguous matches even if one duplicate has the expected orientation.
function matchingCard(rows, card) {
  const matches=rows.filter(row=>row?.position===card.position || row?.card_id===card.card_id)
  const [row]=matches
  if (matches.length===1 && row.position===card.position && row.card_id===card.card_id &&
      row.orientation===card.orientation && (row.name===undefined || row.name===card.name) &&
      (row.position_name===undefined || row.position_name===card.position_name)) return row
}

// A follow-up can cover a subset of positions. Never join by array index.
function orientationHint(original) {
  const analysis=original.metadata?.orientation_analysis?.cards
  if (!Array.isArray(analysis) || !analysis.length)
    return '缺少方向分析，只核对 facts.cards 的实抽牌位和方向，不补写牌义或对照另一方向。'
  const facts=original.facts?.cards, report=original.report?.per_card
  const hint='按 metadata.orientation_analysis.cards 结合场景和关联牌解释候选，未定保留原义。'
  if (!Array.isArray(facts) || !Array.isArray(report)) return hint+'缺逐牌依据，不补写原典。'
  const verified=[]
  for (const card of facts) {
    if (!Number.isInteger(card?.position) || card.position<1 || typeof card.card_id!=='string' || !card.card_id ||
        !['upright','reversed'].includes(card.orientation)) continue
    const entry=matchingCard(report,card)
    if (!entry || ![entry.text,entry.meaning].some(s=>typeof s==='string' && s.trim())) continue
    if (!matchingCard(facts,card) || !matchingCard(analysis,card)) continue
    const label=card.orientation==='reversed'?'逆':'正'
    verified.push(typeof card.name==='string' && card.name.trim()
      ? card.position+'位'+card.name.trim()+label+'位'
      : card.position+label)
  }
  if (!verified.length) return hint+'逐牌依据未核实，不引用牌义。'
  return hint+'只引本轮 report.per_card（'+verified.join(' ')+
    readingText('hints', 'orientation')+
    '首答和追问逐句核对牌名、牌位和方向，不沿用旧答。'
}

const retry='本轮未取得有效独立解读。只提示重试解读，保留原牌阵，不重新抽牌，不用牌面或旧报告自行推断。'

// Keep the original evidence in storage. A failed interpretation must not
// become a new source of card meanings via a later pointer read.
export function tarotSourceView(raw) {
  if(raw?.ok!==true || raw.system!=='tarot')return raw
  const original=raw.result?.original_json
  const report=original?.report
  // Older dual-JSON snapshots stored completion only on the frontend. Keep
  // their cards readable without treating a conflicting or failed cast as valid.
  const frontend=raw.result?.frontend_json
  if(original && !Object.hasOwn(original,'status') && frontend?.status==='ready'
      && Array.isArray(original.facts?.cards) && original.facts.cards.length) {
    const ids=[raw.chart_id,original.cast_id,original.facts.cast_id,frontend.cast_id]
      .filter(id=>id!=null)
    if(new Set(ids).size<=1)return raw
  }
  if(original?.status==='succeeded' && original.cast_id && original.cast_id===raw.chart_id &&
     original.facts?.cast_id===raw.chart_id &&
     report && typeof report==='object' && !Array.isArray(report) && Object.keys(report).length)return raw
  return {ok:false,system:'tarot',code:'TAROT_READING_UNAVAILABLE',
    issues:[{message:retry}],recovery:{action:'retry_interpretation',...(raw.chart_id!=null?{cast_id:raw.chart_id}:{})}}
}

// Oversize replies use the raw dual JSON directory. Keep the verified
// instruction on the first page and on both single and batch reads.
export function tarotPagePolicy(raw,{pointer}={}) {
  const original=raw?.result?.original_json
  if(!original || original.status!=='succeeded')return {}
  const hint=orientationHint(original)
  if(pointer!==undefined)return {auditNote:hint}
  return {fitInline:({page,fits})=>{
    const paths=original.metadata?.orientation_analysis?.cards?.length
      ? ' 按 /result/original_json 下的 facts/cards、report/per_card 和 metadata/orientation_analysis/cards 读取。'
      : ' 按 /result/original_json/facts/cards 核对牌面。'
    const selected={...page,model_view:{status:'paged',instruction:hint+paths}}
    if(fits(selected))return selected
    // The source_record remains available even if no directory fits.
    const {landing,coverage,...compact}=selected
    return compact
  }}
}

/** A tarot reading stores both JSONs; the conversation reads the original cards and spread. */
export function tarotModelResult(raw) {
  const receipt=tarotBaseResult(tarotSourceView(raw))
  if(!receipt?.model_view)return receipt
  const original=receipt.result
  const combinationHint=original.metadata?.card_combinations
    ? readingText('hints', 'combination')
    : ''
  const elementHint=original.metadata?.element_analysis?.centers?.length
    ? readingText('hints', 'elements')
    : readingText('hints', 'unknown')
  return {...receipt,model_view:{...receipt.model_view,
      instruction:'result 为已保存的完整牌阵与解析。按实抽牌面和牌位解读，复用与重解由工具处理。'+combinationHint+elementHint+orientationHint(original)+(original.metadata?.trend_guidance || '趋势牌不能推算具体事件日期。')}}
}

/** A tarot reading stores both JSONs; the conversation reads the original cards and spread. */
export function tarotBaseResult(raw) {
  const dual=raw?.result, original=dual?.original_json, frontend=dual?.frontend_json
  if (raw?.ok!==true || raw.system!=='tarot' || !raw.record_id || !original || !frontend ||
      typeof original!=='object' || typeof frontend!=='object') return raw
  return {...raw, result:original,
    frontend_status:Object.fromEntries(['schema_version','status','reused']
      .filter(key=>Object.hasOwn(frontend,key)).map(key=>[key,frontend[key]])),
    model_view:{status:'complete_original',frontend_pointer:'/frontend_json',
      instruction:'本次牌阵已保存；result 是完整原始牌阵与解析。正文只依据实际抽到的牌与位置，不改动牌面。同一问题的复用与重新解析由工具内部处理。'}}
}

// The receipt records what was saved. Interpretation eligibility is a separate
// decision, including when a legacy report lacks IDs or disagrees with the cast.
export function tarotGuidance(page,raw,extra) {
  if(extra?.analysis?.integrity?.valid===false)
    return {...page,interpretation_allowed:false,interpretation_guidance:retry}
  const view=tarotModelResult(raw)
  if(view.ok===false)return {...page,interpretation_allowed:false,
    interpretation_guidance:retry,recovery:view.recovery}
  if(!view.model_view)return page
  const instruction=view.model_view.instruction
  return page.landing?{...page,model_view:{status:'paged',instruction}}:
    {...page,interpretation_guidance:instruction}
}

export function tarotReadPolicy(raw,options) {
  if(tarotSourceView(raw).ok===false)return {auditNote:retry}
  return tarotPagePolicy(raw,options)
}
