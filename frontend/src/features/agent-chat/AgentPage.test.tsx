import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AuthProvider } from '../../app/auth'
import { LanguageProvider } from '../../app/i18n'
import { installFakeApi } from '../../test/fakeApi'
import { AgentPage } from './AgentPage'
import { answerWithoutAlertBlock } from './chatApi'

function renderPage() {
  return render(
    <LanguageProvider>
      <AuthProvider>
        <MemoryRouter>
          <AgentPage />
        </MemoryRouter>
      </AuthProvider>
    </LanguageProvider>,
  )
}

const REPLY = {
  answer: 'Invoice 3 is flagged.\n\nWhy these invoices have alerts:\n- Invoice A-1001: duplicate',
  proposed_actions: [],
  alerts: [{ invoice_id: 3, invoice_number: 'A-1001', vendor: 'Nile Office Supplies', status: 'FLAGGED', level: 'high',
             score: 70, reasons: [{ code: 'DUPLICATE_INVOICE', text: 'Same vendor and invoice number as an earlier one.' }] }],
  sources: ['get_invoices'],
}

afterEach(() => vi.unstubAllGlobals())

describe('assistant page', () => {
  it('sends the question with the user and shows each alert with its reason', async () => {
    const api = installFakeApi()
    api.signInAs('admin')
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) =>
      url === '/api/chat' ? new Response(JSON.stringify(REPLY), { status: 200 }) : api.fetchMock(url, init))
    vi.stubGlobal('fetch', fetchMock)
    localStorage.setItem('securefin.lang', 'en')
    renderPage()

    await userEvent.type(await screen.findByLabelText('Your question'), 'Which invoices are flagged?')
    const send = screen.getByRole('button', { name: 'Send' })
    await waitFor(() => expect(send).toBeEnabled()) // the signed-in user has loaded
    await userEvent.click(send)

    expect(await screen.findByText('Same vendor and invoice number as an earlier one.')).toBeInTheDocument()
    expect(screen.getByText('Invoice 3 is flagged.')).toBeInTheDocument()
    expect(screen.queryByText(/Why these invoices have alerts/)).not.toBeInTheDocument() // shown as cards instead
    const [url, init] = fetchMock.mock.calls.find(([u]) => u === '/api/chat')!
    expect(url).toBe('/api/chat')
    expect((init!.headers as Record<string, string>).Authorization).toBe('Bearer token-1') // the JWT, not X-User-Id
    expect(JSON.parse(String(init!.body))).toEqual({ message: 'Which invoices are flagged?', history: [] })
  })

  it('sends a proposed payment for approval through the api', async () => {
    const api = installFakeApi()
    api.signInAs('accountant1')
    localStorage.setItem('securefin.lang', 'en')
    renderPage()
    await userEvent.type(await screen.findByLabelText('Your question'), 'Pay Nile Supply Co.')
    const send = screen.getByRole('button', { name: 'Send' })
    await waitFor(() => expect(send).toBeEnabled())
    await userEvent.click(send)
    await userEvent.click(await screen.findByRole('button', { name: 'Send for approval' }))
    expect(await screen.findByText(/Payment request created/)).toBeInTheDocument()
    const call = api.calls.find((c) => c.path === '/payments/propose')!
    expect(call.body).toEqual({ tool: 'create_payment_request', params: { invoice_id: 416, vendor_id: 3, amount: '2300', currency: 'EGP' }, rationale: 'due' })
  })

  it('cuts only the alert block from the answer', () => {
    expect(answerWithoutAlertBlock('Hi.\n\nسبب التنبيهات:\n- x')).toBe('Hi.')
    expect(answerWithoutAlertBlock('No alerts here.')).toBe('No alerts here.')
  })
})
