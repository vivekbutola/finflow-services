export type Session = { access_token: string; refresh_token: string }
export type Wallet = { wallet_id: string; user_id: string; available_balance: string; status: string }
export type Profile = { first_name: string | null; last_name: string | null; auth_user_id: string }
export type Kyc = { kyc_status: string; pan_number_masked: string }
export type Tx = {
  id: string; status: string; created_at: string; from_wallet_id: string; to_wallet_id: string
  amount: string; reference_id: string; initiated_by_user_id: string; failure_reason: string | null
}
export type Notice = { id: string; status: string; updated_at: string; amount: string; is_read: boolean; direction: string }
export type EventItem = { id: string; timestamp: string; action: string }
export type Report = {
  id: string; start: string; end: string; credits: string; debits: string;
  entries: Array<{ id: string; created_at: string; entry_type: string; amount: string; balance_after: string }>
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) { super(message); this.status = status }
}
export async function request<T>(path: string, token = '', method = 'GET', data?: unknown): Promise<T> {
  const [service, ...parts] = path.split('/')
  const response = await fetch('/gateway/' + service + '/api/v1/' + parts.join('/'), {
    method, cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(16000),
    headers: { ...(token ? { Authorization: 'Bearer ' + token } : {}), ...(data ? { 'Content-Type': 'application/json' } : {}) },
    body: data ? JSON.stringify(data) : undefined
  })
  if (response.status === 204) return undefined as T
  const value = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = value?.detail
    const message = Array.isArray(detail) ? detail.map(x => x.msg).join(' · ') : detail
    throw new ApiError(response.status, typeof message === 'string' ? message : 'Service unavailable. Please try again.')
  }
  if (value === null) throw new ApiError(502, 'Unexpected response from service.')
  return value as T
}
export async function optional<T>(promise: Promise<T>) {
  try { return await promise } catch (e) { if (e instanceof ApiError && e.status === 404) return null; throw e }
}
export const money = (s: string) => {
  const [whole, fraction = ''] = s.split('.')
  return '₹' + BigInt(whole).toLocaleString('en-IN') + '.' + (fraction + '00').slice(0, 2)
}
export const when = (s: string) => new Date(s).toLocaleString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })
