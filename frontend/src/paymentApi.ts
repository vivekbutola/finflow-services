export type Payment = {
  id: string
  user_id: string
  wallet_id: string
  payment_reference: string
  provider_name: string
  provider_payment_id: string | null
  payment_type: string
  currency: string
  amount: string
  status: string
  created_at: string
  failure_message: string | null
}
export type History = {items: Payment[], total: number, page: number, page_size: number}
export type Intent = {key: string, amount: string}

const base = '/gateway/payment/api/v1/payments'

export function newIntent(input: string): Intent {
  const amount = input.trim()
  if (!/^[0-9]{1,7}(\.[0-9]{1,2})?$/.test(amount) || !/[1-9]/.test(amount))
    throw new Error('Enter a positive INR amount with up to two decimal places.')
  return {key: crypto.randomUUID(), amount}
}

export async function paymentRequest<T>(token: string, path: string, method = 'GET', intent?: Intent): Promise<T> {
  const response = await fetch(base + path, {
    method, cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(18000),
    headers: {
      Authorization: 'Bearer ' + token,
      ...(intent ? {'Content-Type': 'application/json', 'Idempotency-Key': intent.key} : {})
    },
    body: intent ? JSON.stringify({payment_type:'ADD_MONEY', amount:intent.amount, currency:'INR'}) : undefined
  })
  const result = await response.json().catch(() => null)
  if (!response.ok || !result) {
    const detail = typeof result?.detail === 'string' ? result.detail : 'Payment service unavailable.'
    throw Object.assign(new Error(detail), {status: response.status})
  }
  return result as T
}

export const listPayments = (token: string, page: number) =>
  paymentRequest<History>(token, '?page='+page+'&page_size=10')
export const createPayment = (token: string, intent: Intent) =>
  paymentRequest<Payment>(token, '', 'POST', intent)
export const confirmPayment = (token: string, id: string) =>
  paymentRequest<Payment>(token, '/'+encodeURIComponent(id)+'/simulate-success', 'POST')
