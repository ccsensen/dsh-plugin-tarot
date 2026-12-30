import test from 'node:test'
import assert from 'node:assert/strict'
import {example} from './example-text.mjs'
import {mkdtemp,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {fileURLToPath} from 'node:url'
import {Client} from '@modelcontextprotocol/sdk/client/index.js'
import {StdioClientTransport} from '@modelcontextprotocol/sdk/client/stdio.js'
import {tarotSourceView} from '../src/model.mjs'

async function setup(t,dir,profile='one') {
  const client=new Client({name:'test',version:'1.0.0'})
  const env={TAROT_PLUGIN_DATA_DIR:dir,TAROT_PLUGIN_PROFILE:profile,PATH:process.env.PATH}
  if (process.env.MCP_DATA_ROOT) env.MCP_DATA_ROOT = process.env.MCP_DATA_ROOT
  if(process.env.TAROT_PLUGIN_PYTHON) env.TAROT_PLUGIN_PYTHON=process.env.TAROT_PLUGIN_PYTHON
  await client.connect(new StdioClientTransport({command:process.execPath,env,
    args:[fileURLToPath(new URL('../mcp.mjs',import.meta.url))]}))
  t.after(()=>client.close())
  assert.equal((await client.listTools()).tools.length,5)
  return async (name,args={},error=false)=>{
    const out=await client.callTool({name,arguments:args})
    const text=out.content[0].text
    assert.equal(Boolean(out.isError),error,text.slice(0,400))
    return error ? text : JSON.parse(text)
  }
}

const draw='tarot_read_v1',page='tarot__result_read',history='tarot__history',review='tarot__check_reply'
const base='/result/original_json/'
test('TR6 stores the A/B suggestion separately from the actual default spread',async t=>{
  const dir=await mkdtemp(join(tmpdir(),'tarot-tr6-'))
  t.after(()=>rm(dir,{recursive:true,force:true}))
  const call=await setup(t,dir)
  const result=await call(draw,{question:'我应该怎么做？',option_a:'留在公司',option_b:'跳槽'})
  const read=async pointer=>(await call(page,{record_id:result.record_id,pointer})).value
  assert.equal(await read(base+'facts/reading/template_id'),'celtic_10')
  assert.equal(await read(base+'facts/spread/card_count'),10)
  assert.equal(await read('/result/frontend_json/overview/template_id'),'celtic_10')
  const selection=await read('/additional_analysis/analysis/spread_selection')
  assert.equal(selection.template_id,'decision_ab_5')
  assert.equal(selection.actual_template_id,'celtic_10')
  for(const pointer of [base+'metadata/spread_selection','/result/frontend_json/overview/spread_selection']){
    assert.match(await call(page,{record_id:result.record_id,pointer},true),/快照中不存在该路径/)
  }
})

test('standard MCP and SQLite history',async t=>{
  const dir=await mkdtemp(join(tmpdir(),'tarot-test-'))
  t.after(()=>rm(dir,{recursive:true,force:true}))
  const call=await setup(t,dir)
  const args={question:example('js_career_period'),scene:'career',time_range:{months:3},turn_id:'one'}
  const a=await call(draw,args)
  assert.equal(a.interpretation_mode,'local_rules')
  const record_id=a.record_id
  assert.equal((await call(draw,args)).record_id,record_id)
  const read=async (id,key)=>(await call(page,{record_id:id,pointer:base+key})).value
  assert.equal((await read(record_id,'facts/spread/template_id')),'past_present_future')
  const meta=await read(record_id,'metadata/time_range')
  assert.equal(meta.months,3)
  const cards=await read(record_id,'facts/cards')
  assert.equal(new Set(cards.map(c=>c.card_id)).size,3)
  const batch=await call(page,{record_id,pointers:['metadata/card_combinations/links','metadata/orientation_analysis/cards'].map(k=>base+k)})
  assert.equal(batch.results[0].value.length,3)
  assert.equal(batch.results[1].value[0].orientation,cards[0].orientation)
  assert.ok(batch.auditNote)
  const b=await call(draw,{...args,turn_id:'two'})
  assert.equal(a.cast_id,b.cast_id)
  assert.notEqual(record_id,b.record_id)
  const follow={question:example('js_followup'),followup_cast_id:a.cast_id}
  const c=await call(draw,follow)
  assert.deepEqual(await read(c.record_id,'facts/cards'),cards)
  assert.equal(await read(c.record_id,'metadata/cache_expires_at'),await read(record_id,'metadata/cache_expires_at'))
  assert.equal((await call(review,{record_id,text:example('js_check_reply')})).changed,false)
  const opposite=cards[0].orientation==='upright'?'逆位':'正位'
  await call(review,{record_id,text:cards[0].name+opposite+'。'},true)
  await call(draw,{...follow,time_range:{months:6}},true)
  const recast=await call(draw,{question:args.question,parent_cast_id:a.cast_id,recast_reason:'用户明确要求重新抽牌'})
  assert.notEqual(recast.cast_id,a.cast_id)
  assert.match(await call(draw,follow,true),/TAROT_FOLLOWUP_EXPIRED/)
  const restart=await setup(t,dir)
  assert.deepEqual((await restart(page,{record_id,pointer:base+'facts/cards'})).value,cards)
  const entries=(await restart(history)).items
  assert.equal(entries.length,2)
  assert.equal(entries[1].active,false)
  const other=await setup(t,dir,'other')
  assert.equal((await other(history)).items.length,0)
  await other(page,{record_id},true)
  await other(draw,follow,true)
  await call(draw,{question:example('js_incomplete_choice'),time_range:{months:3}},true)
  await call(draw,{question:'想选阵',template_id:'not_supported'},true)
  await call(page,{record_id,pointer:'/__proto__'},true)
  const large=await call(draw,{question:example('js_coordination'),orientation_policy:'upright_only'})
  assert.equal(await read(large.record_id,'facts/spread/template_id'),'celtic_10')
  assert.ok((await read(large.record_id,'facts/cards')).every(c=>c.orientation==='upright'))
  assert.equal(large.model_view.status,'paged')
  const root=await call(page,{record_id:large.record_id})
  assert.ok(root.members.includes('result'))
  assert.equal((await call(history)).items.length,3)
})
test('failed or mismatched reports cannot bypass the history filter',()=>{
  for(const change of [{status:'failed'},{report:{}},{cast_id:'different'},{facts:{cast_id:'other'}}]){
    const original_json={status:'succeeded',cast_id:'one',facts:{cast_id:'one'},report:{summary:'private'},...change}
    const view=tarotSourceView({ok:true,system:'tarot',chart_id:'one',result:{original_json}})
    assert.equal(view.ok,false)
    assert.equal(view.result,undefined)
  }
})
