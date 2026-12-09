// One conversation shared by the docked assistant and the full /assistant page, so a question asked
// in one place is still there in the other. Without the provider (tests, a page rendered alone) each chat keeps its own.
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react'
import { useAuth } from '../../app/auth'
import { sendChat, type ChatResponse, type ChatTurn } from './chatApi'

export type Entry = { question: string; response: ChatResponse | null; error: string | null }
export type ChatSession = { entries: Entry[]; busy: boolean; ask: (question: string) => Promise<void>; reset: () => void }

const ChatContext = createContext<ChatSession | null>(null)

function useChatState(): ChatSession {
  const auth = useAuth()
  const [entries, setEntries] = useState<Entry[]>([])
  const [busy, setBusy] = useState(false)

  const ask = useCallback(
    async (raw: string) => {
      const question = raw.trim()
      if (!question || busy || auth.status !== 'signed-in') return
      const history: ChatTurn[] = entries.flatMap((x) =>
        x.response ? [{ role: 'user' as const, content: x.question }, { role: 'assistant' as const, content: x.response.answer }] : [],
      )
      setBusy(true)
      setEntries((list) => [...list, { question, response: null, error: null }])
      try {
        const response = await sendChat(question, history)
        setEntries((list) => list.map((x, i) => (i === list.length - 1 ? { ...x, response } : x)))
      } catch (err) {
        const error = err instanceof Error ? err.message : String(err)
        setEntries((list) => list.map((x, i) => (i === list.length - 1 ? { ...x, error } : x)))
      } finally {
        setBusy(false)
      }
    },
    [auth, busy, entries],
  )

  const reset = useCallback(() => setEntries([]), [])
  return useMemo(() => ({ entries, busy, ask, reset }), [entries, busy, ask, reset])
}

export function ChatProvider({ children }: { children: ReactNode }) {
  const session = useChatState()
  return <ChatContext.Provider value={session}>{children}</ChatContext.Provider>
}

/** The shared conversation when there is one, otherwise a conversation of this chat's own. */
export function useChatSession(): ChatSession {
  const shared = useContext(ChatContext)
  const own = useChatState()
  return shared ?? own
}
