import { test } from 'node:test'
import assert from 'node:assert/strict'
import { newIntent, createPayment, listPayments, confirmPayment } from '../src/paymentApi.ts'

test('invalid rupee amounts',()=>{
  for(const amount of ['0','0.00','-12','2e2','2.001','']) assert.throws(()=>newIntent(amount))
})
test('reuse one key after a timeout',async t=>{
  const intent=newIntent('125.50')
  let calls=0
  t.mock.method(globalThis,'fetch',async(path,options)=>{
    assert.equal(path,'/gateway/payment/api/v1/payments')
    assert.equal(options.headers['Idempotency-Key'],intent.key)
    assert.equal(options.headers.Authorization,'Bearer synthetic')
    assert.deepEqual(JSON.parse(options.body),{payment_type:'ADD_MONEY',amount:'125.50',currency:'INR'})
    if(++calls===1) throw new Error('timeout')
    return Response.json({status:'PENDING'})
  })
  await assert.rejects(createPayment('synthetic',intent))
  assert.equal((await createPayment('synthetic',intent)).status,'PENDING')
})
test('history uses paging and checkout uses only the payment ID',async t=>{
  const calls=[]
  t.mock.method(globalThis,'fetch',async(path,opts)=>{
    calls.push([path,opts.method]);assert.equal(opts.body,undefined)
    assert.deepEqual(Object.keys(opts.headers),['Authorization'])
    return Response.json({})
  })
  await listPayments('synthetic',2)
  await confirmPayment('synthetic','id')
  assert.deepEqual(calls,[['/gateway/payment/api/v1/payments?page=2&page_size=10','GET'],
    ['/gateway/payment/api/v1/payments/id/simulate-success','POST']])
})
