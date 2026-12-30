import assert from 'node:assert/strict'
import {createHash} from 'node:crypto'
import {mkdirSync, mkdtempSync, rmSync, writeFileSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import test from 'node:test'

test('private pack uses the configured root, version, allowlist and digest', async t => {
  const root = mkdtempSync(join(tmpdir(), 'tarot-pack-'))
  const prev = process.env.MCP_DATA_ROOT
  t.after(() => {
    if (prev === undefined) delete process.env.MCP_DATA_ROOT
    else process.env.MCP_DATA_ROOT = prev
    rmSync(root, {recursive:true, force:true})
  })
  process.env.MCP_DATA_ROOT = root
  const {dataText} = await import('../src/private-data.mjs?fixture')
  const dir = join(root, 'tarot', 'v1.0.0')
  mkdirSync(dir, {recursive:true})
  const payload = '{"sample":1}'
  const sha256 = createHash('sha256').update(payload).digest('hex')
  const version = value => writeFileSync(join(dir, 'manifest.json'), JSON.stringify({
    schema:1, plugin:'tarot', version:value, files:{'sample.json':{sha256}},
  }))
  assert.throws(() => dataText('sample.json'))
  version('v0')
  assert.throws(() => dataText('sample.json'), /version mismatch/)
  version('v1.0.0')
  assert.throws(() => dataText('../sample.json'), /Unknown data resource/)
  writeFileSync(join(dir, 'sample.json'), 'wrong')
  assert.throws(() => dataText('sample.json'), /Invalid data resource/)
  writeFileSync(join(dir, 'sample.json'), payload)
  assert.equal(dataText('sample.json'), payload)
})
