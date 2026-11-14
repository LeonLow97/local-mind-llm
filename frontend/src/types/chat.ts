export interface Conversation {
  id: string
  title: string
  created_at: string
  updated_at: string
}

export interface ChatMessage {
  id: string
  conversation_id: string
  role: 'user' | 'assistant'
  content: string
  created_at: string
  thinking?: string
  status?: 'streaming' | 'complete' | 'cancelled' | 'error'
  sources?: ChatSource[]
}

export interface ChatSource {
  citation: number
  chunk_id: string
  document_id: string
  filename: string
  chunk_index: number
  score: number
  metadata: Record<string, unknown>
}

export type ChatDeltaEvent = { type: 'thinking' | 'content'; text: string }
export type ChatDoneEvent = { type: 'done'; assistant_message_id: string }
export type ChatErrorEvent = { type: 'error'; message: string; status_code: number }
export type ChatSourcesEvent = { type: 'sources'; sources: ChatSource[] }
export type ChatUpdateEvent = ChatDeltaEvent | ChatSourcesEvent
export type ChatStreamEvent = ChatUpdateEvent | ChatDoneEvent | ChatErrorEvent
