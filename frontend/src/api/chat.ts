import type { ChatDoneEvent, ChatSource, ChatStreamEvent, ChatUpdateEvent } from '../types/chat'
import { ApiError, isRecord, requestResponse } from './client'

export function isChatSource(value: unknown): value is ChatSource {
  return isRecord(value) && typeof value.citation === 'number' && Number.isInteger(value.citation) && value.citation > 0
    && typeof value.chunk_id === 'string' && typeof value.document_id === 'string' && typeof value.filename === 'string'
    && typeof value.chunk_index === 'number' && Number.isInteger(value.chunk_index) && value.chunk_index >= 0
    && typeof value.score === 'number' && Number.isFinite(value.score)
    && isRecord(value.metadata) && !Array.isArray(value.metadata)
}

function parseEvent(name: string, text: string): ChatStreamEvent {
  let data: unknown
  try { data = JSON.parse(text) } catch { /* Validated below. */ }
  if (isRecord(data) && data.type === name) {
    if (name === 'sources' && Array.isArray(data.sources) && data.sources.every(isChatSource)) {
      return { type: name, sources: data.sources }
    }
    if ((name === 'thinking' || name === 'content') && typeof data.text === 'string') {
      return { type: name, text: data.text }
    }
    if (name === 'done' && typeof data.assistant_message_id === 'string' && data.assistant_message_id) {
      return { type: name, assistant_message_id: data.assistant_message_id }
    }
    if (name === 'error' && typeof data.message === 'string' && typeof data.status_code === 'number') {
      return { type: name, message: data.message, status_code: data.status_code }
    }
  }
  throw new Error('The server returned an invalid chat stream.')
}

export async function streamReply(
  conversationId: string, message: string, signal: AbortSignal,
  onDelta: (event: ChatUpdateEvent) => void, documentIds?: string[] | null, model?: string,
): Promise<ChatDoneEvent> {
  const controller = new AbortController()
  const abort = () => controller.abort()
  signal.addEventListener('abort', abort, { once: true })
  if (signal.aborted) abort()
  let timedOut = false
  let timer: ReturnType<typeof setTimeout> | undefined
  const touch = () => {
    clearTimeout(timer)
    timer = setTimeout(() => { timedOut = true; controller.abort() }, 150_000)
  }
  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined
  try {
    touch()
    const response = await requestResponse('/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify({ conversation_id: conversationId, message, document_ids: documentIds ?? undefined, model }),
      signal: controller.signal,
    })
    if (!response.headers.get('Content-Type')?.toLowerCase().startsWith('text/event-stream') || !response.body) {
      throw new Error('The server returned an invalid chat stream.')
    }
    reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let name = 'message'
    let data: string[] = []
    let hasAnswer = false
    while (true) {
      const chunk = await reader.read()
      if (signal.aborted) throw new DOMException('Aborted', 'AbortError')
      touch()
      buffer += decoder.decode(chunk.value, { stream: !chunk.done })
      while (true) {
        const end = buffer.search(/[\r\n]/)
        if (end < 0 || (!chunk.done && buffer[end] === '\r' && end === buffer.length - 1)) break
        const line = buffer.slice(0, end)
        const length = buffer[end] === '\r' && buffer[end + 1] === '\n' ? 2 : 1
        buffer = buffer.slice(end + length)
        if (line === '') {
          if (data.length) {
            const event = parseEvent(name, data.join('\n'))
            if (event.type === 'error') throw new ApiError(event.status_code, event.message)
            if (event.type === 'done') {
              if (!hasAnswer) throw new Error('The server returned an empty answer.')
              return event
            }
            if (event.type === 'content' && event.text.trim()) hasAnswer = true
            if (signal.aborted) throw new DOMException('Aborted', 'AbortError')
            onDelta(event)
          }
          data = []
          name = 'message'
        } else if (!line.startsWith(':')) {
          const colon = line.indexOf(':')
          const field = colon < 0 ? line : line.slice(0, colon)
          const value = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '')
          if (field === 'event') name = value
          if (field === 'data') data.push(value)
        }
      }
      if (chunk.done) throw new Error('The response ended before completion. Please try again.')
    }
  } catch (cause) {
    if (timedOut) throw new Error('Response timed out. Please try again.')
    if (signal.aborted) throw new DOMException('Aborted', 'AbortError')
    if (cause instanceof TypeError) throw new Error('Connection lost while receiving the response. Please try again.')
    throw cause
  } finally {
    clearTimeout(timer)
    signal.removeEventListener('abort', abort)
    controller.abort()
    if (reader) {
      await reader.cancel().catch(() => {})
      reader.releaseLock()
    }
  }
}
