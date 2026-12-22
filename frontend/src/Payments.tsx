import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Chip, LinearProgress, Paper, TextField } from '@mui/material'
import { money, when } from './api'
import { confirmPayment, createPayment, listPayments, newIntent } from './paymentApi'
import type { History, Intent, Payment } from './paymentApi'

type Props = {token:string; expired:()=>void; refresh:number}

export default function Payments({token, expired, refresh}:Props) {
  const [amount, setAmount] = useState('')
  const [history, setHistory] = useState<History>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [retry, setRetry] = useState(false)
  const locked = useRef(false)
  // Keep an unresolved request across page switches, scoped to this access session.
  const claims = token.split('.')[1].replace(/-/g,'+').replace(/_/g,'/')
  const storage = 'finflow.pending.' + JSON.parse(atob(claims)).sub
  const intent = useRef<Intent | undefined>(undefined)

  async function run(action:()=>Promise<void>) {
    if (locked.current) return
    locked.current = true
    setBusy(true)
    setError('')
    try { await action() }
    catch(e) {
      const status = (e as {status?:number}).status
      if(status === 401) { expired(); return }
      if(intent.current && !retry && status && [400,403,404,422].includes(status)) {
        intent.current = undefined
        sessionStorage.removeItem(storage)
        setRetry(false)
      }
      setError(intent.current ? 'Outcome unknown. Check history or retry the same request before starting another payment.'
        : e instanceof Error ? e.message : 'Payment request failed. Refresh history.')
    } finally { locked.current=false; setBusy(false) }
  }

  const load = async (page=1) => setHistory(await listPayments(token,page))
  useEffect(()=>{
    const raw = sessionStorage.getItem(storage)
    if(raw) {
      try {
        const saved = JSON.parse(raw)
        if(typeof saved.amount === 'string' && /^[a-f0-9-]{36}$/.test(saved.key)) {
          intent.current = saved
          setAmount(saved.amount)
          setRetry(true)
        }
      } catch {sessionStorage.removeItem(storage)}
    }
    void run(()=>load())
  },[refresh,token])

  async function add() {
    setNotice('')
    intent.current ??= newIntent(amount)
    setRetry(true)
    sessionStorage.setItem(storage,JSON.stringify(intent.current))
    const payment = await createPayment(token,intent.current)
    intent.current = undefined
    sessionStorage.removeItem(storage)
    setRetry(false)
    setAmount('')
    setNotice('Payment reference '+payment.payment_reference+'. Check the current status below.')
    await load()
  }

  async function settle(p:Payment) {
    setNotice('Checking settlement. If interrupted, refresh this payment before trying again.')
    const payment = await confirmPayment(token,p.id)
    setNotice(payment.status==='SUCCEEDED' ? 'Wallet credited. Open Overview to see the updated balance.'
      : 'Current status: '+payment.status+'. Check history before retrying.')
    await load(history?.page)
  }

  return <>
    {busy && <LinearProgress/>}
    {notice && <Alert severity="info">{notice}</Alert>}
    {error && <Alert severity="warning">{error}</Alert>}
    <Paper className="card">
      <h3>Add money</h3>
      <p>Simulated INR only. Create a payment, then confirm its mock checkout below.</p>
      <form className="period" onSubmit={e=>{e.preventDefault(); void run(add)}}>
        <TextField required inputMode="decimal" label="Amount (INR)" value={amount}
          disabled={busy||retry} onChange={e=>setAmount(e.target.value)}/>
        <Button disabled={busy} type="submit" variant="contained">{retry?'Retry same request':'Create payment'}</Button>
      </form>
    </Paper>
    <Paper className="card">
      <div className="line"><h3>Payment history</h3>
        <Button disabled={busy} onClick={()=>run(()=>load())}>Refresh</Button>
      </div>
      {history?.total===0 && <p>No payments yet.</p>}
      {history?.items.map(p=><div key={p.id} className="row" style={{flexWrap:'wrap'}}>
        <span>{p.payment_reference}<small>{when(p.created_at)} · {p.wallet_id}</small>
          <small>{p.failure_message}</small></span>
        <strong>{money(p.amount)}</strong>
        <Chip size="small" label={p.status} color={p.status==='SUCCEEDED'?'success':p.status==='FAILED'?'error':'default'}/>
        {p.provider_name==='mock' && p.provider_payment_id && p.payment_type==='ADD_MONEY'
          && ['PENDING','PROCESSING'].includes(p.status) &&
          <Button disabled={busy} onClick={()=>run(()=>settle(p))}>{p.status==='PROCESSING'?'Retry settlement':'Confirm simulation'}</Button>}
        {p.status==='PENDING'&&!p.provider_payment_id&&<small>Provider response unknown. Review required.</small>}
      </div>)}
      {history&&<div className="line">
        <Button disabled={busy||history.page<=1} onClick={()=>run(()=>load(history.page-1))}>Previous</Button>
        <small>Page {history.page} · {history.total} payments</small>
        <Button disabled={busy||history.page*history.page_size>=history.total} onClick={()=>run(()=>load(history.page+1))}>Next</Button>
      </div>}
    </Paper>
  </>
}
