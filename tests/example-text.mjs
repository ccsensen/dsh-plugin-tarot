import {dataText} from '../src/private-data.mjs'

const {items}=JSON.parse(dataText('interpretation/validation-examples.json'))
const samples=new Map(items.map(({id,text})=>[id,text]))

export function example(id) {
  const text=samples.get(id)
  if (typeof text!=='string' || !text) throw new Error('Missing test example: '+id)
  return text
}
