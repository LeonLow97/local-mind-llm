import { afterEach, describe, expect, it, vi } from 'vitest'
import { streamReply } from './chat'
import type { ChatStreamEvent } from '../types/chat'

const assistantId = '33333333-3333-4333-8333-333333333333'
const encoder = new TextEncoder()
const frame = (event: ChatStreamEvent) => `event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`
const done: ChatStreamEvent = { type: 'done', assistant_message_id: assistantId }

function liveResponse() {
  let controller!: ReadableStreamDefaultController<Uint8Array>
  const cancel = vi.fn()
  const body = new ReadableStream<Uint8Array>({ start(value) { controller = value }, cancel })
  return {
    response: new Response(body, { headers: { 'Content-Type': 'text/event-stream' } }),
    controller, cancel,
    push: (text: string) => controller.enqueue(encoder.encode(text)),
  }
}

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

describe('streaming chat API', () => {
  it('streams source metadata before tokens and sends the selected scope', async () => {
    const live = liveResponse()
    const fetch = vi.fn().mockResolvedValue(live.response)
    vi.stubGlobal('fetch', fetch)
    const update = vi.fn()
    const sources = [{ citation: 1, chunk_id: 'chunk-id', document_id: 'doc-id', filename: '中文.md', chunk_index: 0, score: 0.9, metadata: { file_type: 'md' } }]
    const result = streamReply('conversation-id', 'What words?', new AbortController().signal, update, ['doc-id'], 'deepseek-r1:8b')
    live.push(frame({ type: 'sources', sources }))
    await vi.waitFor(() => expect(update).toHaveBeenCalledWith({ type: 'sources', sources }))
    live.push(frame({ type: 'content', text: '你好 [1]' }) + frame(done))
    await expect(result).resolves.toEqual(done)
    expect(JSON.parse(fetch.mock.calls[0]![1].body).document_ids).toEqual(['doc-id'])
    expect(JSON.parse(fetch.mock.calls[0]![1].body).model).toBe('deepseek-r1:8b')
  })

  it('preserves an empty document scope and rejects malformed source events', async () => {
    const live = liveResponse()
    const fetch = vi.fn().mockResolvedValue(live.response)
    vi.stubGlobal('fetch', fetch)
    const result = streamReply('conversation-id', 'Hello', new AbortController().signal, vi.fn(), [])
    live.push('event: sources\ndata: {"type":"sources","sources":[{"filename":"bad"}]}\n\n')
    await expect(result).rejects.toThrow('invalid chat stream')
    expect(JSON.parse(fetch.mock.calls[0]![1].body).document_ids).toEqual([])
  })

  it('posts JSON and delivers split thinking and content frames progressively', async () => {
    const live = liveResponse()
    const fetch = vi.fn().mockResolvedValue(live.response)
    vi.stubGlobal('fetch', fetch)
    const onDelta = vi.fn()
    const result = streamReply('conversation-id', 'Hi', new AbortController().signal, onDelta)
    const raw = encoder.encode(frame({ type: 'thinking', text: '你好\nnext thought' }))
    for (let offset = 0; offset < raw.length; offset += 2) live.controller.enqueue(raw.slice(offset, offset + 2))
    await vi.waitFor(() => expect(onDelta).toHaveBeenCalledWith({ type: 'thinking', text: '你好\nnext thought' }))
    live.push(frame({ type: 'content', text: 'Hello' }))
    await vi.waitFor(() => expect(onDelta).toHaveBeenCalledWith({ type: 'content', text: 'Hello' }))
    live.push(frame(done))
    await expect(result).resolves.toEqual(done)
    expect(live.cancel).toHaveBeenCalledOnce()
    expect(fetch).toHaveBeenCalledWith('http://127.0.0.1:8000/chat', expect.objectContaining({
      method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify({ conversation_id: 'conversation-id', message: 'Hi' }),
    }))
  })

  it('handles CRLF, multiline data, comments, and more than one event per chunk', async () => {
    const live = liveResponse()
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(live.response))
    const onDelta = vi.fn()
    const result = streamReply('id', 'Hi', new AbortController().signal, onDelta)
    live.push(': keep-alive\r\nevent: thinking\r\ndata: {"type":"thinking",\r\ndata: "text":"Plan"}\r\n\r')
    live.push(`\n${frame({ type: 'content', text: 'Answer' })}${frame(done)}`)
    await expect(result).resolves.toEqual(done)
    expect(onDelta.mock.calls.map(([event]) => event.text)).toEqual(['Plan', 'Answer'])
  })

  it.each([422, 500, 503])('handles HTTP %s before streaming starts', async (status) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('', { status })))
    await expect(streamReply('id', 'Hi', new AbortController().signal, vi.fn())).rejects.toThrow(`HTTP ${status}`)
  })

  it('handles an error event after partial content and releases the reader', async () => {
    const live = liveResponse()
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(live.response))
    const result = streamReply('id', 'Hi', new AbortController().signal, vi.fn())
    live.push(frame({ type: 'content', text: 'Partial' }) + frame({ type: 'error', message: 'Model unavailable', status_code: 503 }))
    await expect(result).rejects.toMatchObject({ status: 503, message: 'Model unavailable' })
    expect(live.cancel).toHaveBeenCalledOnce()
  })

  it.each(['event: content\ndata: not JSON\n\n', 'event: content\ndata: {"type":"thinking","text":"mismatch"}\n\n'])('rejects malformed SSE frames', async (raw) => {
    const live = liveResponse()
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(live.response))
    const result = streamReply('id', 'Hi', new AbortController().signal, vi.fn())
    live.push(raw)
    await expect(result).rejects.toThrow('invalid chat stream')
    expect(live.cancel).toHaveBeenCalledOnce()
  })

  it('rejects EOF without done even after receiving content', async () => {
    const live = liveResponse()
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(live.response))
    const onDelta = vi.fn()
    const result = streamReply('id', 'Hi', new AbortController().signal, onDelta)
    live.push(frame({ type: 'content', text: 'Partial' }))
    live.controller.close()
    await expect(result).rejects.toThrow('before completion')
    expect(onDelta).toHaveBeenCalledWith({ type: 'content', text: 'Partial' })
  })

  it('rejects thinking-only completion', async () => {
    const live = liveResponse()
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(live.response))
    const result = streamReply('id', 'Hi', new AbortController().signal, vi.fn())
    live.push(frame({ type: 'thinking', text: 'A thought' }) + frame(done))
    await expect(result).rejects.toThrow('empty answer')
  })

  it('aborts the HTTP request and closes its reader when cancelled', async () => {
    const live = liveResponse()
    let upstreamSignal: AbortSignal | undefined
    vi.stubGlobal('fetch', vi.fn(async (_url, options: RequestInit) => {
      upstreamSignal = options.signal as AbortSignal
      upstreamSignal.addEventListener('abort', () => live.controller.error(new DOMException('Aborted', 'AbortError')))
      return live.response
    }))
    const abort = new AbortController()
    const result = streamReply('id', 'Hi', abort.signal, vi.fn())
    const rejection = expect(result).rejects.toMatchObject({ name: 'AbortError' })
    await vi.waitFor(() => expect(upstreamSignal).toBeTruthy())
    abort.abort()
    await rejection
    expect(upstreamSignal!.aborted).toBe(true)
  })

  it('times out an idle request and clears the timeout on completion', async () => {
    vi.useFakeTimers()
    let signal: AbortSignal | undefined
    vi.stubGlobal('fetch', vi.fn((_url, options: RequestInit) => new Promise((_resolve, reject) => {
      signal = options.signal as AbortSignal
      signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
    })))
    const result = streamReply('id', 'Hi', new AbortController().signal, vi.fn())
    const rejection = expect(result).rejects.toThrow('timed out')
    await vi.advanceTimersByTimeAsync(150_000)
    await rejection
    expect(signal!.aborted).toBe(true)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('handles network failures', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    await expect(streamReply('id', 'Hi', new AbortController().signal, vi.fn())).rejects.toThrow('Cannot reach the server')
  })
})
