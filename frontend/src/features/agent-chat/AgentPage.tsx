// The full-page assistant (/assistant). The same conversation as the docked panel (chatSession.tsx).
import { AssistantChat } from './AssistantChat'

export function AgentPage() {
  return (
    <main className="page page--chat">
      <AssistantChat variant="page" autoFocus />
    </main>
  )
}
