import assert from 'node:assert/strict'
import {example} from './example-text.mjs'
import test from 'node:test'
import {plugin} from '../index.mjs'
import {conversation} from '../src/events.mjs'

const timeline=example('js_timeline')
const named=example('js_named_timeline')
const template_id='past_present_future'
const message=(text,kind='user')=>({type:'user/message',data:{source:{kind},content:[{type:'text',text}]}})


function setup() {
  return (events,args,expected=args)=>{
    const ctx=conversation({agent:{session:{id:'unit',snapshotEvents:()=>events}}})
    const before=structuredClone(args)
    assert.deepEqual(plugin.mapRequest(args,plugin.specs[0],ctx),expected)
    assert.deepEqual(args,before)
  }
}

test('TR6 时间阶段问题保留调用方指定的牌阵，忽略旧轮和运行时提示',async t=>{
  const run=await setup(t)
  const args={question:timeline,scene:'reflection'}
  const events=[message(named),message(timeline),message(named,'runtime-context')]
  await run(events,{...args,template_id})
  await run(events,args)
})

test('TR6 明确委托选阵时保持问题、场景和选项原样',async t=>{
  const run=await setup(t)
  const question=example('js_auto_spread')
  await run([message(question)],{question,template_id})
  const args={question:example('js_binary_request'),option_a:example('js_option_a'),option_b:example('js_option_b')}
  await run([message(args.question)],{...args,template_id:'decision_ab_5'})
})

test('TR6 保留用户点名的牌阵，以当前原话为准',async t=>{
  const run=await setup(t)
  for(const text of [named,example('js_no_auto'),example('js_time_alias')]){
    await run([message(timeline),message(text)],{question:timeline,template_id})
  }
  await run([message(example('js_advice_timeline'))],{question:timeline,template_id:'situation_obstacle_advice'})
})

test('TR6 无用户原话、原盘追问及明确重抽保留请求',async t=>{
  const run=await setup(t)
  const args={question:timeline,template_id}
  await run([],args)
  await run([message(timeline)],{...args,followup_cast_id:'old'})
  await run([message(timeline)],{...args,parent_cast_id:'old',recast_reason:'请重抽'})
})
