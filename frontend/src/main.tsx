import Payments from './Payments'
import { useEffect, useState, useRef, FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Alert, Avatar, Button, Chip, CircularProgress, CssBaseline, Dialog, DialogActions,
  DialogContent, DialogTitle, IconButton, LinearProgress, Paper, TextField, ThemeProvider, createTheme
} from '@mui/material'
import {
  ArrowOutward, SouthWest, DashboardOutlined, SwapHoriz, PersonOutline, NotificationsNone,
  ReceiptLongOutlined, AccountBalanceWalletOutlined, Logout, Refresh, Add, Check, Close
} from '@mui/icons-material'
import { ApiError, request, money, optional, when, Session, Wallet, Profile, Kyc, Tx, Notice, Report, EventItem } from './api'
import './style.css'

const theme = createTheme({
  palette: { primary: { main: '#006b58' }, background: { default: '#f4f6f8' }, text: { primary: '#172a32', secondary: '#59717b' } },
  typography: { fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif', button: { textTransform: 'none', fontWeight: 650 } },
  shape: { borderRadius: 12 }, components: { MuiButton: { defaultProps: { disableElevation: true } }, MuiPaper: { defaultProps: { elevation: 0 } } }
})
const pages = ['Overview', 'Transfers', 'Payments', 'Notifications', 'Statements', 'Profile']
const icons = [DashboardOutlined, SwapHoriz, AccountBalanceWalletOutlined, NotificationsNone, ReceiptLongOutlined, PersonOutline]
const brand = <div className="brand"><b>F</b> FinFlow</div>
const message = (e: unknown) => e instanceof ApiError ? e.message : 'Could not reach the service. Check your connection.'
const date = (days = 0) => new Date(Date.now() - days * 86400000).toISOString().slice(0, 10)
function Login({ onLogin, expired }: { onLogin: (s: Session) => void; expired: boolean }) {
  const [register, setRegister] = useState(false), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const [created, setCreated] = useState(false)
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const data = Object.fromEntries(new FormData(e.currentTarget))
    setBusy(true); setError('')
    try {
      if (register) { await request('auth/auth/register', '', 'POST', data); setRegister(false); setCreated(true) }
      else onLogin(await request<Session>('auth/auth/login', '', 'POST', data))
    } catch (e) { setError(message(e)) } finally { setBusy(false) }
  }
  return <div className="login"><section>{brand}<div><small>PERSONAL WALLET</small>
    <h1>Every rupee,<br />in view.</h1><p>Send funds, track transfers and download statements in one place.</p></div>
    <small>SIMULATION · INR</small></section><form onSubmit={submit}>
      <h2>{register ? 'Create your account' : 'Welcome back'}</h2>
      <p>Use synthetic information only. No real money moves.</p>
      {expired && <Alert severity="info">Session expired. Sign in again.</Alert>}
      {created && <Alert severity="success">Account created. Sign in to continue.</Alert>}
      {error && <Alert severity="error">{error}</Alert>}
      <TextField required name="email" type="email" label="Email address" autoComplete="email" />
      <TextField required name="password" type="password" label="Password" autoComplete={register ? 'new-password' : 'current-password'}
        helperText={register ? '8+ characters with upper and lower case, a number and a symbol. Maximum 72 bytes.' : ''} />
      <Button size="large" type="submit" variant="contained" disabled={busy}>{busy ? <CircularProgress size={22} /> : register ? 'Create account' : 'Sign in'}</Button>
      <Button disabled={busy} onClick={() => { setRegister(!register); setError(''); setCreated(false) }}>{register ? 'Already registered? Sign in' : 'New to FinFlow? Create account'}</Button>
    </form></div>
}

function Workspace({ session, exit }: { session: Session; exit: (expired: boolean) => void }) {
  const [page, go] = useState(0), [busy, setBusy] = useState(false), [error, fail] = useState(''), [info, tell] = useState('')
  const [profile, setProfile] = useState<Profile>(), [kyc, setKyc] = useState<Kyc | null>()
  const [wallet, setWallet] = useState<Wallet | null>(), [txs, setTxs] = useState<Tx[]>([]), [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(1), [notices, setNotices] = useState<Notice[]>([])
  const [report, setReport] = useState<Report>(), [saved, setSaved] = useState<Report[]>([])
  const [selected, select] = useState<Tx>(), [events, setEvents] = useState<EventItem[]>([])
  const [send, openSend] = useState(false), [draft, setDraft] = useState<{ to_wallet_id: string; amount: string; reference_id: string }>()
  const [uncertain, setUncertain] = useState(false)
  const lock = useRef(false)
  const api = <T,>(path: string, method = 'GET', data?: unknown) => request<T>(path, session.access_token, method, data)
  async function run(fn: () => Promise<void>) {
    if (lock.current) return
    lock.current = true; setBusy(true); fail(''); tell('')
    try { await fn() } catch (e) {
      if (e instanceof ApiError && e.status === 401) exit(true)
      else fail(message(e))
    } finally { setBusy(false); lock.current = false }
  }
  async function history(n = 1) {
    const data = await api<{ items: Tx[]; total: number }>('transaction/transactions?page_size=10&page=' + n)
    setTxs(data.items); setTotal(data.total); setOffset(n)
  }
  const [paymentRefresh, setPaymentRefresh] = useState(0)
  async function load(p: number) {
    if (p === 2) setPaymentRefresh(value => value + 1)
    if (p === 0 || p === 1) {
      const results = await Promise.allSettled([
        optional(api<Wallet>('wallet/wallet')).then(setWallet), history(),
        p === 0 ? api<Profile>('user/users/me').then(setProfile) : Promise.resolve()
      ])
      for (const r of results) if (r.status === 'rejected') throw r.reason
    }
    if (p === 5) setProfile(await api<Profile>('user/users/me'))
    if (p === 5) setKyc(await optional(api<Kyc>('user/users/me/kyc')))
    if (p === 3) {
      let stale = false
      try { await api('notification/notifications/sync', 'POST') } catch (e) {
        if (e instanceof ApiError && e.status === 401) throw e
        stale = true
      }
      setNotices(await api<Notice[]>('notification/notifications'))
      if (stale) fail('Sync failed. Showing saved notifications.')
    }
    if (p === 4) setSaved(await api<Report[]>('reporting/reports/statements'))
  }
  useEffect(() => { void run(() => load(page)) }, [page])
  const isMine = (t: Tx) => t.initiated_by_user_id === (wallet?.user_id ?? profile?.auth_user_id)
  async function transfer() {
    if (!draft || !wallet || wallet.status !== 'ACTIVE') return
    let result: Tx
    try {
      result = await api<Tx>('transaction/transactions/transfer', 'POST', { ...draft, currency: 'INR', from_wallet_id: wallet.wallet_id })
    } catch (e) {
      if (!(e instanceof ApiError) || e.status >= 500) { setUncertain(true); fail('Outcome unknown. Retry with the same reference or check history.'); return }
      throw e
    }
    openSend(false); setDraft(undefined); setUncertain(false)
    if (result.status === 'SUCCESS') tell('Transfer completed.')
    else fail(result.status === 'PENDING' ? 'Transfer pending review. Do not send again.' : 'Transfer failed. Check transaction details before retrying.')
    await load(page)
  }
  const sendButton = <Button disabled={busy || wallet?.status !== 'ACTIVE'} variant="contained" startIcon={<ArrowOutward />} onClick={() => openSend(true)}>{uncertain ? 'Review transfer' : 'Send money'}</Button>
  const list = <Paper className="card"><div className="line"><h3>{page === 0 ? 'Recent transfers' : 'Transfer history'}</h3>
    {page === 0 ? <Button disabled={busy} onClick={() => go(1)}>View all</Button> : sendButton}</div>
    {!busy && !txs.length && <p>No transfers to display.</p>}
    {txs.slice(0, page === 0 ? 5 : 10).map(t => <button className="row" disabled={busy} key={t.id} onClick={() => {
      select(t); setEvents([]); void run(async () => {
        const path = 'audit/audit/transactions/' + t.id
        await api(path + '/sync', 'POST'); setEvents(await api<EventItem[]>(path))
      })
    }}><Avatar>{isMine(t) ? <ArrowOutward /> : <SouthWest />}</Avatar><span>{isMine(t) ? 'To ' + t.to_wallet_id : 'From ' + t.from_wallet_id}<small>{when(t.created_at)}</small></span>
      <strong>{money(t.amount)}</strong><Chip size="small" label={t.status} color={t.status === 'SUCCESS' ? 'success' : t.status === 'FAILED' ? 'error' : 'default'} variant="outlined" /></button>)}
    {page === 1 && <div className="line"><Button disabled={offset === 1 || busy} onClick={() => run(() => history(offset - 1))}>Previous</Button>
      Page {offset} · {total} records<Button disabled={offset * 10 >= total || busy} onClick={() => run(() => history(offset + 1))}>Next</Button></div>}</Paper>
  const alert = error && <Alert severity="error" onClose={() => fail('')}>{error}</Alert>
  return <div className="layout"><aside>{brand}<nav>{pages.map((p, i) => {
    const Icon = icons[i]; return <Button key={p} disabled={busy} startIcon={<Icon />} className={page === i ? 'active' : ''} onClick={() => go(i)}>{p}</Button>
  })}</nav><Button startIcon={<Logout />} disabled={busy} onClick={() => run(async () => {
    try { await api('auth/auth/logout', 'POST', { refresh_token: session.refresh_token }) } finally { exit(false) }
  })}>Sign out</Button></aside>
    <main><header className="line"><div><small>PERSONAL ACCOUNT · SIMULATED INR</small><h2>{pages[page]}</h2></div>
      <div className="actions"><IconButton aria-label="Refresh" disabled={busy} onClick={() => run(() => load(page))}><Refresh /></IconButton>
        <Avatar>{profile?.first_name?.[0] ?? 'F'}</Avatar></div></header>
      {busy && <LinearProgress />}{!send && !selected && alert}{info && <Alert severity="success">{info}</Alert>}
      {page === 0 && <><div className="grid"><section className="balance"><div className="line">Available balance <small>{wallet?.status}</small></div>
        <h1>{wallet ? money(wallet.available_balance) : wallet === null ? 'Set up your wallet' : '—'}</h1>
        <div>{wallet?.wallet_id ?? 'Personal INR wallet'}</div></section>
        <Paper className="card"><h3>{profile?.first_name ? 'Hello, ' + profile.first_name : 'Quick actions'}</h3>
          {wallet === null ? <Button variant="contained" disabled={busy} onClick={() => run(async () => setWallet(await api<Wallet>('wallet/wallet/create', 'POST')))}>Create wallet</Button> : sendButton}
          <Button startIcon={<Add />} disabled={busy} onClick={() => go(2)}>Add money</Button>
          <Button disabled={busy} onClick={() => go(4)}>View account statements</Button></Paper></div>{list}</>}
      {page === 1 && list}
      {page === 2 && <Payments token={session.access_token} expired={() => exit(true)} refresh={paymentRefresh} />}
      {page === 3 && <Paper className="card"><h3>Wallet activity</h3>{!busy && !notices.length && <p>No notifications to display.</p>}
        {notices.map(n => <div className="row" key={n.id}><span>{n.direction} · {money(n.amount)} · {n.status}<small>{when(n.updated_at)}</small></span>
          {n.is_read ? <Check /> : <Button disabled={busy} onClick={() => run(async () => { await api('notification/notifications/' + n.id + '/read', 'PATCH'); setNotices(notices.map(x => x.id === n.id ? { ...x, is_read: true } : x)) })}>Mark read</Button>}</div>)}</Paper>}
      {page === 4 && <Paper className="card"><h3>Account statements</h3><p>Wallet credits and debits by UTC date. Up to 366 days and 500 entries per statement.</p>
        <form className="period" onSubmit={e => {
          e.preventDefault(); const data = Object.fromEntries(new FormData(e.currentTarget))
          void run(async () => { setReport(await api<Report>('reporting/reports/statements', 'POST', data)); await load(4) })
        }}>
          <TextField type="date" label="From" name="start" defaultValue={date(29)} required />
          <TextField type="date" label="Through" name="end" defaultValue={date()} required />
          <Button variant="contained" type="submit" disabled={busy}>Generate</Button></form>
        {report && <article><div className="line"><h3>{report.start} — {report.end}</h3><Button onClick={() => window.print()}>Print / Save PDF</Button></div>
          <p>Credits {money(report.credits)} · Debits {money(report.debits)}</p>
          {report.entries.length === 0 && <p>No ledger activity in this period.</p>}
          {report.entries.map(r => <div className="row" key={r.id}><span>{r.entry_type}<small>{when(r.created_at)}</small></span>
            <strong>{money(r.amount)}</strong><span>Balance {money(r.balance_after)}</span></div>)}</article>}
        <section><h3>Saved statements</h3>{saved.map(r => <Button disabled={busy} key={r.id} onClick={() => run(async () => setReport(await api<Report>('reporting/reports/statements/' + r.id)))}>{r.start} — {r.end}</Button>)}</section></Paper>}
      {page === 5 && <div className="grid"><Paper className="card"><h3>Personal details</h3>{profile && <form onSubmit={e => {
        e.preventDefault(); const data = Object.fromEntries(new FormData(e.currentTarget))
        void run(async () => { setProfile(await api<Profile>('user/users/me', 'PUT', data)); tell('Profile saved.') })
      }}>
        <TextField label="First name" name="first_name" defaultValue={profile.first_name ?? ''} required />
        <TextField label="Last name" name="last_name" defaultValue={profile.last_name ?? ''} required />
        <Button disabled={busy} type="submit" variant="contained">Save profile</Button></form>}</Paper>
        <Paper className="card"><h3>Simulated KYC</h3><p>Use invented values only. Never enter real identity details.</p>
          {kyc ? <><Chip label={kyc.kyc_status} /><p>{kyc.pan_number_masked}</p></> : kyc === null && <form onSubmit={e => {
            e.preventDefault(); const data = Object.fromEntries(new FormData(e.currentTarget))
            void run(async () => setKyc(await api<Kyc>('user/users/me/kyc', 'POST', data)))
          }}><TextField required label="Synthetic PAN" name="pan_number" placeholder="AAAAA9999A" />
            <TextField required label="Synthetic Aadhaar last 4" name="aadhaar_last4" inputProps={{ pattern: '[0-9]{4}' }} />
            <Button disabled={busy} type="submit" variant="contained">Submit for review</Button></form>}</Paper></div>}
      <Dialog fullWidth maxWidth="xs" open={send} onClose={() => { if (!busy) { openSend(false); if (!uncertain) setDraft(undefined) } }}>
        <DialogTitle>{draft ? 'Review transfer' : 'Send money'}</DialogTitle><DialogContent>{alert}
          {draft ? <><h2>{money(draft.amount)}</h2><p>From {wallet?.wallet_id}</p><p>To {draft.to_wallet_id}</p><small>Reference {draft.reference_id}</small>
            <p>{uncertain ? 'The previous response was lost. Retry this same reference only.' : 'Only the recipient can return a completed transfer.'}</p></> :
            <form id="send" onSubmit={e => {
              e.preventDefault(); const data = new FormData(e.currentTarget), to = String(data.get('to')).trim().toUpperCase(), amount = String(data.get('amount'))
              if (to === wallet?.wallet_id || !/^WAL-[A-F0-9]{12}$/.test(to)) return fail('Enter another valid WAL identifier.')
              if (!/^[0-9]{1,15}(\.[0-9]{1,2})?$/.test(amount) || !/[1-9]/.test(amount)) return fail('Enter a positive amount with up to two decimal places.')
              fail(''); setDraft({ to_wallet_id: to, amount, reference_id: crypto.randomUUID() })
            }}><TextField label="Recipient wallet ID" required name="to" placeholder="WAL-0123456789AB" />
              <TextField label="Amount (INR)" required name="amount" inputMode="decimal" /></form>}</DialogContent>
        <DialogActions><Button disabled={busy} onClick={() => { openSend(false); if (!uncertain) setDraft(undefined) }}>Close</Button>
          {draft ? <Button disabled={busy || wallet?.status !== 'ACTIVE'} variant="contained" onClick={() => run(transfer)}>{uncertain ? 'Retry same transfer' : 'Confirm transfer'}</Button> :
            <Button variant="contained" type="submit" form="send">Review</Button>}</DialogActions></Dialog>
      <Dialog open={!!selected} onClose={() => select(undefined)} fullWidth maxWidth="xs">
        <DialogTitle className="line">Transfer details<IconButton aria-label="Close" onClick={() => select(undefined)}><Close /></IconButton></DialogTitle>
        {selected && <DialogContent>{alert}<h2>{money(selected.amount)} · {selected.status}</h2>
          <p>{selected.from_wallet_id} → {selected.to_wallet_id}</p><small>Reference {selected.reference_id}</small>
          {selected.failure_reason && <Alert severity="warning">{selected.failure_reason}</Alert>}
          <h3>Activity log</h3>{busy && <LinearProgress />}{events.map(v => <p key={v.id}>{v.action.replaceAll('_', ' ')}<small>{when(v.timestamp)}</small></p>)}
          {wallet?.wallet_id === selected.to_wallet_id && selected.status === 'SUCCESS' && <Button disabled={busy} onClick={() => {
            if (!confirm('Return ' + money(selected.amount) + ' to ' + selected.from_wallet_id + '?')) return
            void run(async () => {
              const r = await api<Tx>('transaction/transactions/' + selected.id + '/reverse', 'POST', {})
              select(undefined); tell(r.status === 'REVERSED' ? 'Funds returned.' : 'Return pending review.'); await load(page)
            })
          }}>Return funds to sender</Button>}</DialogContent>}</Dialog>
    </main></div>
}

function App() {
  const [session, setSession] = useState<Session>(), [expired, setExpired] = useState(false)
  return <ThemeProvider theme={theme}><CssBaseline />{session ?
    <Workspace session={session} exit={value => { setExpired(value); setSession(undefined) }} /> :
    <Login onLogin={setSession} expired={expired} />}</ThemeProvider>
}
createRoot(document.getElementById('root')!).render(<App />)
