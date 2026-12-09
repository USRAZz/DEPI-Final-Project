import { authHeaders } from '../../api/client'
// POST /api/chat: the api checks the session and forwards to services/agent /v1/chat with the user's
// own id and role (services/api/app/assistant.py). Shapes = securefin_contracts ChatRequest / ChatResponse.
// VITE_CHAT_URL overrides the address.

export type RiskLevel = 'low' | 'medium' | 'high'

export interface ChatTurn {
  role: 'user' | 'assistant'
  content: string
}

export interface RiskReason {
  code: string
  text: string
}

export interface InvoiceAlert {
  invoice_id: number
  invoice_number: string | null
  vendor: string | null
  status: string | null
  level: RiskLevel | null
  score: number | null
  reasons: RiskReason[]
}

export interface ProposedAction {
  tool: 'create_payment_request'
  params: { invoice_id: number; vendor_id: number; amount: string; currency: string }
  rationale: string
}

export interface ChatResponse {
  answer: string
  proposed_actions: ProposedAction[]
  alerts: InvoiceAlert[]
  sources: string[]
}

const CHAT_URL = (import.meta.env.VITE_CHAT_URL as string | undefined) ?? '/api/chat'
const MAX_HISTORY = 10 // the agent uses the last 10 turns

// The agent adds the alert reasons as text under the answer for plain clients (services/agent/app/alerts.py).
// This page shows them as cards instead, so the text block is cut off here.
const ALERT_BLOCK_TITLES = ['\n\nWhy these invoices have alerts:', '\n\nسبب التنبيهات:']

export function answerWithoutAlertBlock(answer: string): string {
  const at = Math.min(...ALERT_BLOCK_TITLES.map((title) => answer.indexOf(title)).filter((i) => i >= 0), answer.length)
  return answer.slice(0, at).trimEnd()
}

export async function sendChat(message: string, history: ChatTurn[]): Promise<ChatResponse> {
  // the signed-in user's JWT, from the one place that keeps it (api/client.ts); the api takes the role from it
  const res = await fetch(CHAT_URL, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify({ message, history: history.slice(-MAX_HISTORY) }),
  })
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`)
  const body = (await res.json()) as Partial<ChatResponse>
  return { answer: body.answer ?? '', proposed_actions: body.proposed_actions ?? [], alerts: body.alerts ?? [],
           sources: body.sources ?? [] }
}
