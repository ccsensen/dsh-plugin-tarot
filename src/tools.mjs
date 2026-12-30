import {dshSchema,publishSnapshot,readSnapshot} from './pages/adapter.mjs'
import {conversation} from './events.mjs'
import {callWithHistory} from './host-history.mjs'
import {localCall} from './local-client.mjs'
import {pageSpec,readPage} from './result-read.mjs'

const record_id=pageSpec.inputSchema.properties.record_id
const schema=(properties,required=[])=>({type:'object',properties,additionalProperties:false,required})

export function specsFor(plugin) {
  return [...plugin.specs,pageSpec,{
    name:'tarot__history',
    description:'按问题查找本地塔罗牌阵，返回最近一次记录编号。过期或被替换的牌阵只供查阅。',
    inputSchema:schema({query:{type:'string',maxLength:500},limit:{type:'integer',minimum:1,maximum:30},
      cursor:{type:'string',maxLength:512}}),
  },{
    name:'tarot__retry',
    description:'按失败的记录编号在原牌阵重试解读，不会重抽。仅限仍在复用期内的牌阵。',
    inputSchema:schema({record_id},['record_id']),
  },{
    name:'tarot__check_reply',
    description:'核对拟回复中能识别的方向对照、邻接关系及趋势日期。以返回的 text 为准。',
    inputSchema:schema({record_id,text:{type:'string',minLength:1,maxLength:20000}},['record_id','text']),
  }]
}

const fits=value=>Buffer.byteLength(JSON.stringify(value))<=24*1024

export async function executeTool(plugin,spec,args,context) {
  const native=context.profile.startsWith('dsh/')
  if(native && spec.name===pageSpec.name && args.record_id?.startsWith('rp_'))
    return readSnapshot(plugin,args,context)
  const mapped=plugin.mapRequest(args,spec,context)
  const raw=await callWithHistory(localCall,spec.name,mapped,context)
  if (!raw.ok || !raw.result) return raw
  if(native && spec.name!==pageSpec.name) return publishSnapshot(plugin,spec,args,context,raw)
  const safe=plugin.sourceView(raw)
  if (!safe.ok) return {...safe,record_id:raw.record_id,
    recovery:{...safe.recovery,record_id:raw.record_id,tool:'tarot__retry'}}
  if (spec.name===pageSpec.name) {
    return {...readPage(safe,args),...plugin.pagePolicy(safe,{pointer:args.pointer??''})}
  }
  const page=initialView(plugin,safe,raw)
  if(!raw.additional_analysis)return page
  const full={...page,additional_analysis:raw.additional_analysis}
  return fits(full) ? full : {...page,additional_analysis_ref:{record_id:raw.record_id,pointer:'/additional_analysis'}}
}

function initialView(plugin,safe,raw) {
  const {additional_analysis,...legacy}=safe
  const view=plugin.project(legacy)
  const {facts,metadata,status,cast_id}=safe.result.original_json
  const base={ok:true,system:'tarot',record_id:raw.record_id,chart_id:cast_id,cast_id,
    interpretation_mode:metadata.interpretation_mode,result_meta:{source_record:raw.record_id}}
  if (fits({...view,...base})) return {...view,...base}
  const compact={...base,status,reused:metadata.reused,cache_expires_at:metadata.cache_expires_at,
    question:metadata.current_question,spread_selection:metadata.spread_selection,spread:facts.spread.name,
    cards:facts.cards.map(({position,position_name,name,orientation,card_id})=>
      ({position,position_name,name,orientation,card_id})),
    trend_guidance:metadata.trend_guidance,
    available_pointers:['facts/cards','report/per_card','report/summary','report/combinations',
      'report/actions','metadata/card_combinations/links','metadata/orientation_analysis/cards',
      'metadata/element_analysis','report_markdown'].map(k=>'/result/original_json/'+k)}
  const first=plugin.pagePolicy(safe).fitInline({page:compact,fits})
  // Keep the reading close to the original cards even when the full audit data needs paging.
  const report=safe.result.original_json.report
  if (fits({...first,report})) return {...first,report}
  if (fits({...first,summary:report.summary})) return {...first,summary:report.summary}
  return first
}

export function installTools(ctx,plugin) {
  ctx.effect(()=>ctx.skills.register({name:'tarot-method',source:'bundled',
    description:'塔罗选阵、抽牌、牌义、组合和应期限制。',content:plugin.method}))
  for (const spec of specsFor(plugin)) {
    ctx.effect(()=>ctx.tools.register({
      name:spec.name,description:spec.description,parameters:dshSchema(spec),
      timeoutMs:150000,isConcurrencySafe:()=>false,
      output:{schema:{type:'object',additionalProperties:true},
        render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},
      async execute(args,exec) {
        const result=await executeTool(plugin,spec,args,conversation(exec))
        if(!result.ok)throw new Error(JSON.stringify(result))
        return JSON.parse(JSON.stringify(result))
      },
    }))
  }
}
