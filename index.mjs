import {dataText, expandMethod} from './src/private-data.mjs'
import {readFileSync} from 'node:fs'
import {installTools} from './src/tools.mjs'
import {tarotModelResult,tarotPagePolicy,tarotSourceView} from './src/model.mjs'
export const name='professional-tarot'
export const inject=['tools','skills']
const specs=JSON.parse(readFileSync(new URL('./tools.json',import.meta.url),'utf8'))
for (const spec of specs) {
  if (typeof spec.description === 'string') spec.description=expandMethod(spec.description)
}
const method=expandMethod(readFileSync(new URL('./skills/method.md',import.meta.url),'utf8'))
  .replace('{{interpretation.method}}', () => dataText('interpretation/method.md').trim())

// Preserve the caller's explicit template, including in timeline questions.
function mapRequest(args) {
  return args
}

export const plugin={system:'tarot',specs,method,mapRequest,project:tarotModelResult,
  sourceView:tarotSourceView,pagePolicy:tarotPagePolicy}

export function apply(ctx) {
  installTools(ctx,plugin)
}
