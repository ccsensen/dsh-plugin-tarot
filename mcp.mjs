#!/usr/bin/env node
import {randomUUID} from 'node:crypto'
import Ajv from 'ajv'
import addFormats from 'ajv-formats'
import {Server} from '@modelcontextprotocol/sdk/server/index.js'
import {StdioServerTransport} from '@modelcontextprotocol/sdk/server/stdio.js'
import {ListToolsRequestSchema, CallToolRequestSchema} from '@modelcontextprotocol/sdk/types.js'
import {plugin} from './index.mjs'
import {executeTool, specsFor} from './src/tools.mjs'

// MCP tools do not have access to the client's conversation. Ask for a verbatim copy.
const ajv = new Ajv({strict:false, ownProperties:true})
addFormats(ajv)
const specs = new Map()
const tools = specsFor(plugin).map(spec => {
  const inputSchema = structuredClone(spec.inputSchema)
  if (spec.name==='tarot_read_v1') {
    inputSchema.properties.user_text = {type:'string',minLength:1,maxLength:20000,
      description:'本轮用户原话，用于区分要求自动选阵和明确点名牌阵。'}
  }
  if (['tarot_read_v1','tarot__retry'].includes(spec.name)) {
    inputSchema.properties.turn_id = {type:'string',minLength:1,maxLength:200,
      description:'同一轮请求重试时使用相同编号。新一轮请使用不同编号。'}
  }
  specs.set(spec.name,{spec,validate:ajv.compile(inputSchema)})
  return {name:spec.name, description:spec.description, inputSchema}
})
const server = new Server({name:'dsh-plugin-tarot',version:'0.1.0-preview.1'},
  {capabilities:{tools:{}},instructions:plugin.method})
server.setRequestHandler(ListToolsRequestSchema, async () => ({tools}))
server.setRequestHandler(CallToolRequestSchema, async (request, extra) => {
  const entry = specs.get(request.params.name)
  const input = request.params.arguments ?? {}
  try {
    if (!entry || !entry.validate(input)) throw new Error('请按工具参数定义填写。' +
      (entry ? ajv.errorsText(entry.validate.errors) : '未知工具'))
    const {user_text:source = '',turn_id,...args} = input
    const profile = 'mcp/' + (process.env.TAROT_PLUGIN_PROFILE || 'local')
    const result = await executeTool(plugin, entry.spec, args, {
      profile, source:source || args.question || '', turn:[profile, turn_id ?? randomUUID()], signal:extra.signal,
    })
    return {content:[{type:'text',text:JSON.stringify(result)}], isError:!result.ok}
  } catch (error) {
    return {content:[{type:'text',text:error.message}], isError:true}
  }
})
await server.connect(new StdioServerTransport())
