import type { ChatMessage, Conversation } from '../types/chat'
import { isRecord, requestJson } from './client'
import { isChatSource } from './chat'

function isConversation(value: unknown): value is Conversation {
  return isRecord(value) && typeof value.id === 'string' && typeof value.title === 'string'
    && typeof value.created_at === 'string' && typeof value.updated_at === 'string'
}

function isMessage(value: unknown): value is ChatMessage {
  return isRecord(value) && typeof value.id === 'string' && typeof value.conversation_id === 'string'
    && (value.role === 'user' || value.role === 'assistant') && typeof value.content === 'string'
    && typeof value.created_at === 'string'
    && (value.sources === undefined || (Array.isArray(value.sources) && value.sources.every(isChatSource)))
}

export async function listConversations(signal?: AbortSignal): Promise<Conversation[]> {
  const data = await requestJson('/conversations', { signal })
  if (!Array.isArray(data) || !data.every(isConversation)) throw new Error('Could not read conversation history.')
  return data
}

export async function createConversation(signal?: AbortSignal): Promise<Conversation> {
  const data = await requestJson('/conversations', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}', signal,
  })
  if (!isConversation(data)) throw new Error('Could not read the new conversation.')
  return data
}

export async function getMessages(id: string, signal?: AbortSignal): Promise<ChatMessage[]> {
  const data = await requestJson(`/conversations/${encodeURIComponent(id)}/messages`, { signal })
  if (!Array.isArray(data) || !data.every(isMessage)) throw new Error('Could not read conversation messages.')
  return data
}

export async function deleteConversation(id: string): Promise<void> {
  await requestJson(`/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' })
}

export async function renameConversation(id: string, title: string): Promise<Conversation> {
  const data = await requestJson(`/conversations/${encodeURIComponent(id)}`, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title }),
  })
  if (!isConversation(data)) throw new Error('Could not read the renamed conversation.')
  return data
}
