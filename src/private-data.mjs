import {createHash} from 'node:crypto'
import {readFileSync, realpathSync} from 'node:fs'
import {isAbsolute, join, relative, sep} from 'node:path'
import {fileURLToPath} from 'node:url'

const base = process.env.MCP_DATA_ROOT || fileURLToPath(new URL('../../mcp-data/', import.meta.url))
const plugin = 'tarot'
const version = 'v1.0.0'
let files, root

// Only static, manifest-listed names are used by the plugin.
export function dataText(name) {
  if (!files) {
    if (!isAbsolute(base)) throw new Error('MCP_DATA_ROOT must be absolute')
    root = realpathSync(join(base, plugin, version))
    const index = JSON.parse(readFileSync(join(root, 'manifest.json'), 'utf8'))
    if (index.schema !== 1 || index.plugin !== plugin || index.version !== version) throw new Error('Data pack version mismatch')
    files = index.files
  }
  if (!Object.hasOwn(files, name)) throw new Error('Unknown data resource')
  const path = realpathSync(join(root, name))
  const rel = relative(root, path)
  if (rel.split(sep)[0] === '..' || isAbsolute(rel)) throw new Error('Invalid data path')
  const bytes = readFileSync(path)
  if (createHash('sha256').update(bytes).digest('hex') !== files[name].sha256)
    throw new Error('Invalid data resource: ' + name)
  return bytes.toString('utf8')
}

let reading
export function readingText(section, key) {
  reading ??= JSON.parse(dataText('interpretation/reading-copy.json'))
  const text = reading[section]?.[key]
  if (typeof text !== 'string' || !text) throw new Error('Missing reading text: ' + section + '.' + key)
  return text
}

export function expandMethod(template) {
  return template.replace(/\{\{reading:(\w+)\}\}/g, (_, key) => readingText('method', key))
}
