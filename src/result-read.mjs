import {readPage as selectPage, READ_SCHEMA} from './pages/index.mjs'
const pointerSchema = {type:'string', maxLength:8192, pattern:'^(?:/.*)?$'}
const bytes = value => Buffer.byteLength(JSON.stringify(value))
const budget = 24 * 1024

export const pageSpec = {
  name: 'tarot__result_read', operation: 'result_read',
  description: '应期表的 full_table 可原样传入本工具读取完整条件与依据。成员未内联时，用一次本工具的pointers读取1–6个节点（合计24KB），过大节点返回landing；也可继续用单pointer。只读本体系已保存的工具快照，不重新计算。pointer定位值；cursor按Unicode码点续读字符串或按目录成员续读，limit仅限制目录条数，不限制字符串字数。selection可按零基右开码点range、严格literal（重复时指定零基occurrence）或显式delimiter字符政策选末个已终止段；精确选段超预算须缩小，不截断冒称完整。哈希与coverage仅指保存的值或选段，不证明原书页、语义句读或OCR已核验。',
  inputSchema: {type:'object', additionalProperties:false, required:['record_id'], properties:{
    record_id:{type:'string', pattern:'^req_[0-9a-f]{32}$'}, pointer:pointerSchema,
    pointers:{type:'array', items:pointerSchema, minItems:1, maxItems:6},
    cursor:{type:'integer', minimum:0}, limit:{type:'integer', minimum:1, maximum:100},
    selection:READ_SCHEMA.properties.selection,
  }},
}

function atPointer(root, pointer) {
  if (pointer === '') return root
  if (!pointer.startsWith('/') || /~(?![01])/.test(pointer)) throw new Error('JSON Pointer 格式错误')
  for (const item of pointer.slice(1).split('/')) {
    const key = item.replaceAll('~1','/').replaceAll('~0','~')
    if (root === null || typeof root !== 'object' || !Object.hasOwn(root,key) ||
        (Array.isArray(root) && !/^(0|[1-9]\d*)$/.test(key))) throw new Error('快照中不存在该路径')
    root = root[key]
  }
  return root
}

export function readPage(snapshot, args) {
  // Keep the original local response shape for pre-upgrade record IDs.
  if (Object.hasOwn(args,'selection')) {
    const {record_id,...options}=args
    const page=selectPage(snapshot,options)
    return {ok:true,record_id,...page}
  }
  if (args.pointers && (args.pointer !== undefined || args.cursor !== undefined))
    throw new Error('请用单一路径续读，或单独填写 pointers。')
  const nodes = args.pointers ?? [args.pointer ?? '']
  const allowance = Math.floor(budget / nodes.length)
  const offset = args.cursor ?? 0
  const pages = nodes.map(pointer => {
    const value = atPointer(snapshot, pointer)
    const page = {pointer, found:true}
    if (!offset && bytes(value) <= allowance) return {...page, value, complete:true,coverage:{exhaustive:true}}
    const text = typeof value === 'string'
    if (!text && (!value || typeof value !== 'object')) throw new Error('标量无法续读')
    const values = text ? Array.from(value) : Object.keys(value)
    if (offset >= values.length) throw new Error('续读位置超出范围')
    const part = values.slice(offset, offset + (text ? Math.floor(allowance / 6) : args.limit ?? 50))
    const end = offset + part.length
    return {...page, cursor:offset, total:values.length, complete:false,
      ...(text ? {text:part.join('')} : {members:part}),
      ...(end < values.length ? {next_cursor:end} : {})}
  })
  return {ok:true, record_id:args.record_id, ...(pages.length===1 ? pages[0] : {results:pages})}
}
