import {test} from 'node:test'
import assert from 'node:assert/strict'
import {money,request,optional} from '../src/api.ts'

test('preserves paise and Indian digit grouping',()=>{
  assert.equal(money('999999999999999.9900'),'₹99,99,99,99,99,99,999.99')
  assert.equal(money('0.1'),'₹0.10')
})
test('forwards bearer token and decimal strings through gateway',async t=>{
  t.mock.method(globalThis,'fetch',async (path,init)=>{
    assert.equal(path,'/gateway/transaction/api/v1/transactions/transfer')
    assert.equal(init.headers.Authorization,'Bearer synthetic')
    assert.equal(JSON.parse(init.body).amount,'0.10')
    return Response.json({status:'PENDING'})
  })
  const result=await request('transaction/transactions/transfer','synthetic','POST',{amount:'0.10'})
  assert.equal(result.status,'PENDING')
})
test('only a missing record is optional',async t=>{
  t.mock.method(globalThis,'fetch',async ()=>Response.json({}, {status:404}))
  assert.equal(await optional(request('wallet/wallet')),null)
  await assert.rejects(optional(Promise.reject(new Error('offline'))))
})
