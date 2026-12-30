// DSH uses owner-scoped immutable pages. Existing plugin IDs still use SQLite.
import {mkdir} from 'node:fs/promises'
import {pageRoot} from '../host-history.mjs'
import {publishResult,readResult,READ_SCHEMA} from './index.mjs'
import {separateAnalysis,appendAnalysis,annotateRead} from './additional-analysis.mjs'
import {tarotBaseResult,tarotGuidance,tarotReadPolicy} from '../model.mjs'

const system='tarot'
export function dshSchema(spec) {
  return spec.name===system+'__result_read' ? READ_SCHEMA : spec.inputSchema
}

async function owner(context) {
  const cwd=pageRoot()
  await mkdir(cwd,{recursive:true,mode:0o700})
  return {...context,cwd,ownerSessionId:context.profile}
}

export async function readSnapshot(plugin,args,context) {
  const call=await owner(context)
  let source
  const view=value=>value
  const page=await readResult(call,system,args,{sourceView:raw=>source=view(raw)})
  return annotateRead(page,source,(value,options)=>tarotReadPolicy(value,options,call))
}

export async function publishSnapshot(plugin,spec,args,context,response) {
  const call=await owner(context)
  const {original,analysis}=separateAnalysis(system,response)
  const raw=original
  const value=tarotBaseResult(raw)
  const basis=()=>plugin.inputBasis?.(args,spec,response)
  let output=await publishResult(call,system,raw,{modelValue:value})
  output=await appendAnalysis(call,system,output,analysis,{basis,source:original,decorate:tarotGuidance})
  const fields={record_id:raw.record_id,chart_id:raw.chart_id,cast_id:raw.chart_id,
    interpretation_mode:raw.result?.original_json?.metadata?.interpretation_mode}
  return {...fields,...output}
}
