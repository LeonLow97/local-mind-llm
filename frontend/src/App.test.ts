import { createApp, nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App.vue'
import type { ChatMessage, ChatStreamEvent, Conversation } from './types/chat'

let app: ReturnType<typeof createApp> | undefined
const firstId = '11111111-1111-4111-8111-111111111111'
const secondId = '22222222-2222-4222-8222-222222222222'
const now = '2026-01-01T00:00:00Z'

function conversation(id: string, title = 'Saved chat'): Conversation {
  return { id, title, created_at: now, updated_at: now }
}

function message(id: string, content: string, role: 'user' | 'assistant' = 'user'): ChatMessage {
  return { id: crypto.randomUUID(), conversation_id: id, content, role, created_at: now }
}

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
}

function frame(event: ChatStreamEvent) {
  return `event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`
}

function liveResponse() {
  let controller!: ReadableStreamDefaultController<Uint8Array>
  const response = new Response(new ReadableStream<Uint8Array>({ start(value) { controller = value } }), {
    headers: { 'Content-Type': 'text/event-stream' },
  })
  return {
    response, controller,
    push: (event: ChatStreamEvent) => controller.enqueue(new TextEncoder().encode(frame(event))),
  }
}

async function abortable(result: Promise<Response>, signal?: AbortSignal | null): Promise<Response> {
  let abort = () => {}
  const cancelled = new Promise<Response>((_resolve, reject) => {
    abort = () => reject(new DOMException('Aborted', 'AbortError'))
    if (signal?.aborted) abort()
    else signal?.addEventListener('abort', abort, { once: true })
  })
  try { return await Promise.race([result, cancelled]) }
  finally { signal?.removeEventListener('abort', abort) }
}

function server(initial: Conversation[] = [], initialMessages: ChatMessage[] = []) {
  const conversations = [...initial]
  const histories = new Map(initial.map((item) => [item.id, initialMessages.filter((entry) => entry.conversation_id === item.id)]))
  let onChat: ((body: { conversation_id: string; message: string }, options: RequestInit) => Promise<Response>) | undefined
  let listError = false
  let renameError = false
  let onHistory: ((id: string, signal?: AbortSignal | null) => Promise<Response>) | undefined
  let onList: ((signal?: AbortSignal | null) => Promise<Response>) | undefined
  let modelNames = ['qwen3:4b', 'deepseek-r1:8b']
  let modelsError = false
  const fetch = vi.fn(async (url: string, options: RequestInit = {}) => {
    const path = new URL(url).pathname
    const method = options.method || 'GET'
    if (path === '/models') return modelsError ? json({ detail: 'Ollama is unavailable.' }, 503) : json({
      models: modelNames.map((name) => ({ name, installed: true, loaded: name === 'qwen3:4b' })),
      default_model: 'qwen3:4b',
    })
    if (path === '/documents' && method === 'GET') return json([])
    if (path === '/conversations' && method === 'GET') {
      if (onList) return onList(options.signal)
      if (listError) throw new TypeError('Failed to fetch')
      return json([...conversations].sort((a, b) => b.updated_at.localeCompare(a.updated_at)))
    }
    if (path === '/conversations' && method === 'POST') {
      const item = conversation(crypto.randomUUID(), 'New chat')
      conversations.unshift(item)
      histories.set(item.id, [])
      return json(item, 201)
    }
    const match = path.match(/^\/conversations\/([^/]+)(\/messages)?$/)
    if (match) {
      const id = match[1]!
      if (!histories.has(id)) return json({ detail: 'Conversation not found.' }, 404)
      if (method === 'GET') return onHistory ? await onHistory(id, options.signal) : json(histories.get(id))
      if (method === 'PATCH') {
        if (renameError) return json({ detail: 'Could not save the title. Please try again.' }, 503)
        const item = conversations.find((entry) => entry.id === id)!
        item.title = (JSON.parse(options.body as string) as { title: string }).title.trim()
        return json(item)
      }
      if (method === 'DELETE') {
        histories.delete(id)
        conversations.splice(conversations.findIndex((item) => item.id === id), 1)
        return new Response(null, { status: 204 })
      }
    }
    if (path === '/chat' && method === 'POST') {
      const body = JSON.parse(options.body as string) as { conversation_id: string; message: string }
      const result = onChat ? await abortable(onChat(body, options), options.signal) : json({ reply: 'A reply from the server.' })
      if (result.headers.get('Content-Type')?.startsWith('text/event-stream')) return result
      if (result.ok) {
        const data = await result.clone().json()
        const assistant = message(body.conversation_id, data.reply, 'assistant')
        histories.get(body.conversation_id)!.push(message(body.conversation_id, body.message), assistant)
        const item = conversations.find((entry) => entry.id === body.conversation_id)!
        if (item.title === 'New chat') item.title = body.message
        item.updated_at = new Date().toISOString()
        return new Response(frame({ type: 'content', text: data.reply })
          + frame({ type: 'done', assistant_message_id: assistant.id }), {
          headers: { 'Content-Type': 'text/event-stream' },
        })
      }
      return result
    }
    throw new Error(`Unexpected request: ${method} ${path}`)
  })
  vi.stubGlobal('fetch', fetch)
  return {
    conversations, histories, fetch,
    setModels: (names: string[]) => { modelNames = names },
    setModelsError: (value: boolean) => { modelsError = value },
    setChat: (handler: NonNullable<typeof onChat>) => { onChat = handler },
    setListError: (value: boolean) => { listError = value },
    setRenameError: (value: boolean) => { renameError = value },
    setHistory: (handler: NonNullable<typeof onHistory>) => { onHistory = handler },
    setList: (handler: NonNullable<typeof onList>) => { onList = handler },
    chatCalls: () => fetch.mock.calls.filter(([url]) => new URL(url).pathname === '/chat'),
  }
}

function mount() {
  const root = document.createElement('div')
  document.body.append(root)
  app = createApp(App)
  app.mount(root)
  return root
}

async function ready(root: HTMLElement) {
  await nextTick()
  await vi.waitFor(() => {
    expect(root.querySelector('.history-loading')).toBeNull()
    expect(root.querySelector<HTMLButtonElement>('.new-chat-button')?.disabled).toBe(false)
  })
  await nextTick()
}

async function enterPrompt(root: HTMLElement, value: string) {
  const input = root.querySelector('textarea')!
  input.value = value
  input.dispatchEvent(new Event('input', { bubbles: true }))
  await nextTick()
  return input
}

function enter(input: HTMLTextAreaElement, options: KeyboardEventInit = {}) {
  input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, ...options }))
}

function contents(root: HTMLElement) {
  return [...root.querySelectorAll('.message-content')].map((item) => item.textContent)
}

beforeEach(() => {
  const storage = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
    removeItem: (key: string) => storage.delete(key),
    clear: () => storage.clear(),
  })
})

afterEach(() => {
  app?.unmount()
  app = undefined
  document.body.replaceChildren()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('persistent chat UI', () => {
  it('selects an unloaded model, shows loading feedback, and remembers it across refreshes', async () => {
    const api = server([conversation(firstId)])
    const live = liveResponse()
    api.setChat(async () => live.response)
    let root = mount()
    await ready(root)
    const select = root.querySelector<HTMLSelectElement>('#chat-model')!
    expect(select.textContent).toContain('deepseek-r1:8b · Not loaded')
    select.value = 'deepseek-r1:8b'
    select.dispatchEvent(new Event('change', { bubbles: true }))
    await nextTick()
    enter(await enterPrompt(root, 'Hello'))
    await vi.waitFor(() => expect(api.chatCalls()).toHaveLength(1))
    expect(JSON.parse(api.chatCalls()[0]![1]!.body as string).model).toBe('deepseek-r1:8b')
    expect(root.querySelector('.pending-message')?.textContent).toContain('Loading deepseek-r1:8b')
    expect(select.disabled).toBe(true)
    live.push({ type: 'thinking', text: 'Consider this' })
    await vi.waitFor(() => expect(root.querySelector('.pending-message')?.textContent).toContain('Thinking'))
    live.push({ type: 'content', text: 'Hello there' })
    await vi.waitFor(() => expect(root.querySelector('.pending-message')?.textContent).toContain('Writing'))
    app!.unmount()
    app = undefined
    document.body.replaceChildren()
    root = mount()
    await ready(root)
    expect(root.querySelector<HTMLSelectElement>('#chat-model')?.value).toBe('deepseek-r1:8b')
  })

  it('does not silently replace a saved model that is no longer installed', async () => {
    localStorage.setItem('local.selectedModel', 'missing-model')
    server([conversation(firstId)])
    const root = mount()
    await ready(root)
    expect(root.querySelector('#model-status')?.textContent).toContain('no longer installed')
    expect(root.querySelector<HTMLButtonElement>('.send-button')?.disabled).toBe(true)
    const select = root.querySelector<HTMLSelectElement>('#chat-model')!
    select.value = 'qwen3:4b'
    select.dispatchEvent(new Event('change', { bubbles: true }))
    await enterPrompt(root, 'Hello')
    expect(root.querySelector<HTMLButtonElement>('.send-button')?.disabled).toBe(false)
  })

  it('recovers model discovery failures and handles an empty model list', async () => {
    const api = server([conversation(firstId)])
    api.setModelsError(true)
    const root = mount()
    await ready(root)
    expect(root.querySelector('#model-status')?.textContent).toContain('Ollama is unavailable')
    expect(root.querySelector<HTMLSelectElement>('#chat-model')?.disabled).toBe(true)
    api.setModelsError(false)
    api.setModels([])
    root.querySelector<HTMLButtonElement>('.model-refresh')!.click()
    await vi.waitFor(() => expect(root.querySelector('#model-status')?.textContent).toContain('No installed chat models'))
    api.setModels(['custom-chat:latest'])
    root.querySelector<HTMLButtonElement>('.model-refresh')!.click()
    await vi.waitFor(() => expect(root.querySelector('#model-status')?.textContent).toContain('Models refreshed'))
    expect(root.querySelector<HTMLSelectElement>('#chat-model')?.value).toBe('custom-chat:latest')
  })

  it('uses the current document scope when retrying a retrieval failure', async () => {
    const api = server([conversation(firstId)])
    api.setChat(async () => json({ detail: 'Document search is unavailable.' }, 503))
    const root = mount()
    await ready(root)
    enter(await enterPrompt(root, 'What words did I learn?'))
    await vi.waitFor(() => expect(root.querySelector('.chat-error')?.textContent).toContain('Document search'))
    root.querySelectorAll<HTMLInputElement>('.document-scope input[type="radio"]')[2]!.click()
    await nextTick()
    api.setChat(async () => json({ reply: 'Document search is disabled for this reply.' }))
    root.querySelector<HTMLButtonElement>('.chat-error button')!.click()
    await vi.waitFor(() => expect(api.chatCalls()).toHaveLength(2))
    const body = JSON.parse(api.chatCalls()[1]![1]!.body as string)
    expect(body.document_ids).toEqual([])
    await vi.waitFor(() => expect(root.querySelector('.chat-error')).toBeNull())
  })

  it('preserves the chat and prompt draft while visiting documents', async () => {
    server([conversation(firstId)], [message(firstId, 'Saved history')])
    const root = mount()
    await ready(root)
    await enterPrompt(root, 'An unfinished prompt')
    root.querySelector<HTMLButtonElement>('.documents-toggle')!.click()
    await vi.waitFor(() => expect(root.querySelector('.document-upload')).not.toBeNull())
    expect(root.querySelector('h1')?.textContent).toBe('Documents')
    expect(root.querySelector<HTMLElement>('.chat-area')?.style.display).toBe('none')
    root.querySelector<HTMLButtonElement>('.documents-toggle')!.click()
    await vi.waitFor(() => expect(root.querySelector('.document-upload')).toBeNull())
    expect(root.querySelector('textarea')?.value).toBe('An unfinished prompt')
    expect(contents(root)).toEqual(['Saved history'])
    expect(localStorage.getItem('local.selectedConversation')).toBe(firstId)
  })

  it('restores the selected conversation and messages on a new page load', async () => {
    const api = server([conversation(firstId), conversation(secondId, 'Other chat')], [
      message(firstId, 'First history'), message(secondId, 'Restored history'),
    ])
    localStorage.setItem('local.selectedConversation', secondId)
    const root = mount()
    await ready(root)
    expect(contents(root)).toEqual(['Restored history'])
    expect(api.chatCalls()).toHaveLength(0)
    expect(root.querySelectorAll('.conversation-link')).toHaveLength(2)
    app!.unmount()
    root.remove()
    const refreshed = mount()
    await ready(refreshed)
    expect(contents(refreshed)).toEqual(['Restored history'])
  })

  it('creates, selects, and deletes conversations', async () => {
    const api = server([conversation(firstId), conversation(secondId, 'Other chat')], [
      message(firstId, 'First history'), message(secondId, 'Second history'),
    ])
    const root = mount()
    await ready(root)
    root.querySelectorAll<HTMLButtonElement>('.conversation-link')[1]!.click()
    await vi.waitFor(() => expect(contents(root)).toEqual(['Second history']))
    root.querySelectorAll<HTMLButtonElement>('.delete-conversation')[1]!.click()
    await vi.waitFor(() => expect(contents(root)).toEqual(['First history']))
    expect(api.histories.has(secondId)).toBe(false)
    await ready(root)
    root.querySelector<HTMLButtonElement>('.new-chat-button')!.click()
    await ready(root)
    expect(api.conversations).toHaveLength(2)
    expect(contents(root)).toEqual([])
    expect(api.conversations[0]!.title).toBe('New chat')
  })

  it('does not submit blank input, Shift+Enter, or IME composition', async () => {
    const api = server()
    const root = mount()
    await ready(root)
    let input = await enterPrompt(root, ' \n\t ')
    enter(input)
    input = await enterPrompt(root, 'Hello')
    enter(input, { shiftKey: true })
    enter(input, { isComposing: true })
    await nextTick()
    expect(api.chatCalls()).toHaveLength(0)
    expect(contents(root)).toEqual([])
  })

  it('renames a conversation and restores its saved title after remounting', async () => {
    const api = server([conversation(firstId), conversation(secondId, 'Other chat')], [message(firstId, 'Saved history')])
    const root = mount()
    await ready(root)
    root.querySelector<HTMLButtonElement>('[aria-label="Rename Saved chat"]')!.click()
    await nextTick()
    const input = root.querySelector<HTMLInputElement>('[aria-label="Conversation title"]')!
    expect(document.activeElement).toBe(input)
    input.value = '  Architecture notes  '
    input.dispatchEvent(new Event('input', { bubbles: true }))
    root.querySelector('form[aria-label="Rename conversation"]')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await vi.waitFor(() => expect(root.querySelector('h1')?.textContent).toBe('Architecture notes'))
    await vi.waitFor(() => expect(root.querySelector('.conversation-rename')).toBeNull())
    expect(api.fetch.mock.calls.some(([, options = {}]) => options.method === 'PATCH'
      && options.body === JSON.stringify({ title: 'Architecture notes' }))).toBe(true)
    expect(contents(root)).toEqual(['Saved history'])
    expect(api.conversations[1]!.title).toBe('Other chat')
    app!.unmount()
    root.remove()
    const refreshed = mount()
    await ready(refreshed)
    expect(refreshed.querySelector('h1')?.textContent).toBe('Architecture notes')
    expect(refreshed.querySelector('[aria-label="Rename Architecture notes"]')).not.toBeNull()
  })

  it('rejects a blank title and cancels renaming with Escape', async () => {
    const api = server([conversation(firstId)])
    const root = mount()
    await ready(root)
    root.querySelector<HTMLButtonElement>('.rename-conversation')!.click()
    await nextTick()
    const input = root.querySelector<HTMLInputElement>('[aria-label="Conversation title"]')!
    expect(input.maxLength).toBe(120)
    input.value = '  '
    input.dispatchEvent(new Event('input', { bubbles: true }))
    await nextTick()
    expect(root.querySelector<HTMLButtonElement>('[aria-label="Save conversation title"]')!.disabled).toBe(true)
    root.querySelector('.conversation-rename')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await nextTick()
    expect(root.querySelector('.conversation-rename')).toBeNull()
    expect(document.activeElement).toBe(root.querySelector('.rename-conversation'))
    expect(api.fetch.mock.calls.some(([, options = {}]) => options.method === 'PATCH')).toBe(false)
  })

  it('keeps the title draft and allows retry when renaming fails', async () => {
    const api = server([conversation(firstId)])
    api.setRenameError(true)
    const root = mount()
    await ready(root)
    root.querySelector<HTMLButtonElement>('.rename-conversation')!.click()
    await nextTick()
    const input = root.querySelector<HTMLInputElement>('[aria-label="Conversation title"]')!
    input.value = 'Retry this title'
    input.dispatchEvent(new Event('input', { bubbles: true }))
    root.querySelector('.conversation-rename')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await vi.waitFor(() => expect(root.querySelector('.rename-error')?.textContent).toContain('Could not save'))
    expect(input.value).toBe('Retry this title')
    expect(root.querySelector('h1')?.textContent).toBe('Saved chat')
    api.setRenameError(false)
    root.querySelector('.conversation-rename')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await vi.waitFor(() => expect(root.querySelector('h1')?.textContent).toBe('Retry this title'))
    await vi.waitFor(() => expect(root.querySelector('.conversation-rename')).toBeNull())
  })

  it('creates a conversation before sending the first prompt and reloads saved messages', async () => {
    const api = server()
    const root = mount()
    await ready(root)
    enter(await enterPrompt(root, 'What is a load balancer?'))
    await vi.waitFor(() => expect(contents(root)).toEqual(['What is a load balancer?', 'A reply from the server.']))
    const id = api.conversations[0]!.id
    expect(JSON.parse(api.chatCalls()[0]![1]!.body as string)).toEqual({
      conversation_id: id, message: 'What is a load balancer?', model: 'qwen3:4b',
    })
    await vi.waitFor(() => expect(root.querySelector('h1')?.textContent).toBe('What is a load balancer?'))
    expect(api.histories.get(id)).toHaveLength(2)
  })

  it('shows loading, prevents duplicate sends, and preserves the next draft', async () => {
    const api = server([conversation(firstId)])
    let resolve!: (response: Response) => void
    api.setChat(() => new Promise<Response>((done) => { resolve = done }))
    const root = mount()
    await ready(root)
    const input = await enterPrompt(root, 'Hello')
    enter(input)
    await vi.waitFor(() => expect(root.querySelector('.pending-message')?.textContent).toContain('Preparing response'))
    await enterPrompt(root, 'Next question')
    enter(input)
    expect(input.value).toBe('Next question')
    expect(api.chatCalls()).toHaveLength(1)
    resolve(json({ reply: 'An answer' }))
    await vi.waitFor(() => expect(contents(root)).toEqual(['Hello', 'An answer']))
    expect(input.value).toBe('Next question')
  })

  it('handles a network failure and retries without duplicating the exchange', async () => {
    const api = server([conversation(firstId)])
    let calls = 0
    api.setChat(async () => {
      if (++calls === 1) throw new TypeError('Failed to fetch')
      return json({ reply: 'Recovered' })
    })
    const root = mount()
    await ready(root)
    enter(await enterPrompt(root, 'Hello'))
    await vi.waitFor(() => expect(root.querySelector('[role="alert"]')?.textContent).toContain('Cannot reach the server'))
    expect(contents(root)).toEqual([])
    root.querySelector<HTMLButtonElement>('.chat-error button')!.click()
    await vi.waitFor(() => expect(contents(root)).toEqual(['Hello', 'Recovered']))
    expect(api.histories.get(firstId)).toHaveLength(2)
  })

  it('keeps a saved reply when refreshing fails and does not resend it', async () => {
    const api = server([conversation(firstId)])
    api.setChat(async () => {
      api.setListError(true)
      return json({ reply: 'Saved reply' })
    })
    const root = mount()
    await ready(root)
    enter(await enterPrompt(root, 'Hello'))
    await vi.waitFor(() => expect(root.querySelector('[role="alert"]')?.textContent).toContain('Reply saved'))
    expect(contents(root)).toEqual(['Hello', 'Saved reply'])
    api.setListError(false)
    root.querySelector<HTMLButtonElement>('.chat-error button')!.click()
    await vi.waitFor(() => expect(root.querySelector('[role="alert"]')).toBeNull())
    expect(api.chatCalls()).toHaveLength(1)
    expect(api.histories.get(firstId)).toHaveLength(2)
  })

  it('cancels generation when selecting another conversation', async () => {
    const api = server([conversation(firstId), conversation(secondId, 'Other chat')], [message(secondId, 'Other history')])
    let signal: AbortSignal | undefined
    api.setChat((_body, options) => {
      signal = options.signal as AbortSignal
      return new Promise<Response>((_resolve, reject) => {
        signal!.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
      })
    })
    const root = mount()
    await ready(root)
    enter(await enterPrompt(root, 'First prompt'))
    await vi.waitFor(() => expect(api.chatCalls()).toHaveLength(1))
    root.querySelectorAll<HTMLButtonElement>('.conversation-link')[1]!.click()
    await vi.waitFor(() => expect(contents(root)).toEqual(['Other history']))
    expect(signal!.aborted).toBe(true)
    expect(api.histories.get(firstId)).toEqual([])
    expect(localStorage.getItem('local.selectedConversation')).toBe(secondId)
    expect(root.querySelector('.chat-error')).toBeNull()
  })

  it('renders thinking and Markdown answer chunks progressively and keeps thoughts only in memory', async () => {
    const api = server([conversation(firstId)])
    const live = liveResponse()
    api.setChat(async () => live.response)
    const root = mount()
    await ready(root)
    enter(await enterPrompt(root, 'Explain'))
    await vi.waitFor(() => expect(api.chatCalls()).toHaveLength(1))
    const sources = [{ citation: 1, chunk_id: 'chunk-id', document_id: 'doc-id', filename: '中文词汇.md', chunk_index: 0, score: 0.9, metadata: {} }]
    live.push({ type: 'sources', sources })
    await vi.waitFor(() => expect(root.querySelector('.message-sources')?.textContent).toContain('中文词汇.md'))
    live.push({ type: 'thinking', text: 'First thought' })
    await vi.waitFor(() => expect(root.querySelector('.thinking-text')?.textContent).toBe('First thought'))
    expect(root.querySelector<HTMLDetailsElement>('.thinking-section')!.open).toBe(true)
    live.push({ type: 'thinking', text: ' and more' })
    await vi.waitFor(() => expect(root.querySelector('.thinking-text')?.textContent).toBe('First thought and more'))
    expect(api.histories.get(firstId)).toEqual([])
    live.push({ type: 'content', text: '## Answer\n\nHello' })
    await vi.waitFor(() => expect(root.querySelector('.markdown-content h2')?.textContent).toBe('Answer'))
    expect(root.querySelector<HTMLDetailsElement>('.thinking-section')!.open).toBe(false)
    expect(root.querySelector('.pending-message')?.textContent).toContain('Writing')
    live.push({ type: 'content', text: ' world' })
    await vi.waitFor(() => expect(root.querySelector('.markdown-content p')?.textContent).toBe('Hello world'))
    const assistant = message(firstId, '## Answer\n\nHello world', 'assistant')
    assistant.sources = sources
    api.histories.set(firstId, [message(firstId, 'Explain'), assistant])
    live.push({ type: 'done', assistant_message_id: assistant.id })
    await vi.waitFor(() => expect(root.querySelector('.stop-generation')).toBeNull())
    expect(root.querySelector('.thinking-text')?.textContent).toBe('First thought and more')
    app!.unmount()
    root.remove()
    const refreshed = mount()
    await ready(refreshed)
    expect(refreshed.querySelector('.thinking-section')).toBeNull()
    expect(refreshed.querySelector('.markdown-content p')?.textContent).toBe('Hello world')
    expect(refreshed.querySelector('.message-sources')?.textContent).toContain('中文词汇.md')
  })

  it('stops partial generation without saving it and preserves the next draft', async () => {
    const api = server([conversation(firstId)])
    const live = liveResponse()
    let signal!: AbortSignal
    api.setChat(async (_body, options) => {
      signal = options.signal as AbortSignal
      signal.addEventListener('abort', () => live.controller.error(new DOMException('Aborted', 'AbortError')))
      return live.response
    })
    const root = mount()
    await ready(root)
    enter(await enterPrompt(root, 'Explain'))
    await vi.waitFor(() => expect(api.chatCalls()).toHaveLength(1))
    live.push({ type: 'content', text: 'A partial answer' })
    await vi.waitFor(() => expect(root.querySelector('.markdown-content')?.textContent).toBe('A partial answer'))
    const input = await enterPrompt(root, 'My next prompt')
    root.querySelector<HTMLButtonElement>('[aria-label="Stop generation"]')!.click()
    await vi.waitFor(() => expect(root.querySelector('.response-note')?.textContent).toContain('Stopped'))
    expect(signal.aborted).toBe(true)
    expect(root.querySelector('.stop-generation')).toBeNull()
    expect(input.value).toBe('My next prompt')
    expect(api.histories.get(firstId)).toEqual([])
    expect(root.querySelector('.chat-error')).toBeNull()
  })

  it('marks an incomplete response and retries without duplicating partial messages', async () => {
    const api = server([conversation(firstId)])
    const live = liveResponse()
    api.setChat(async () => live.response)
    const root = mount()
    await ready(root)
    enter(await enterPrompt(root, 'Explain'))
    await vi.waitFor(() => expect(api.chatCalls()).toHaveLength(1))
    live.push({ type: 'content', text: 'Partial' })
    live.controller.close()
    await vi.waitFor(() => expect(root.querySelector('.response-note')?.textContent).toContain('Incomplete'))
    expect(root.querySelector('.chat-error')?.textContent).toContain('before completion')
    expect(api.histories.get(firstId)).toEqual([])
    api.setChat(async () => json({ reply: 'Recovered answer' }))
    root.querySelector<HTMLButtonElement>('.chat-error button')!.click()
    await vi.waitFor(() => expect(contents(root)).toEqual(['Explain', 'Recovered answer']))
    expect(api.histories.get(firstId)).toHaveLength(2)
  })

  it('reloads an already committed answer when the done event was lost', async () => {
    const api = server([conversation(firstId)])
    const live = liveResponse()
    api.setChat(async () => live.response)
    const root = mount()
    await ready(root)
    enter(await enterPrompt(root, 'Explain'))
    await vi.waitFor(() => expect(api.chatCalls()).toHaveLength(1))
    live.push({ type: 'content', text: 'Saved answer' })
    api.histories.set(firstId, [message(firstId, 'Explain'), message(firstId, 'Saved answer', 'assistant')])
    live.controller.close()
    await vi.waitFor(() => expect(root.querySelector('.chat-error')).not.toBeNull())
    root.querySelector<HTMLButtonElement>('.chat-error button')!.click()
    await vi.waitFor(() => expect(root.querySelector('.chat-error')).toBeNull())
    expect(contents(root)).toEqual(['Explain', 'Saved answer'])
    expect(api.chatCalls()).toHaveLength(1)
  })

  it('allows navigation while the saved reply is waiting for a list refresh', async () => {
    const api = server([conversation(firstId), conversation(secondId)], [message(secondId, 'Second chat')])
    const root = mount()
    await ready(root)
    let listSignal: AbortSignal | null | undefined
    api.setList((signal) => {
      listSignal = signal
      return new Promise((_resolve, reject) => {
        signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
      })
    })
    enter(await enterPrompt(root, 'Question'))
    await vi.waitFor(() => expect(listSignal).toBeTruthy())
    root.querySelectorAll<HTMLButtonElement>('.conversation-link')[1]!.click()
    await vi.waitFor(() => expect(contents(root)).toEqual(['Second chat']))
    expect(listSignal?.aborted).toBe(true)
    expect(root.querySelector('.chat-error')).toBeNull()
  })

  it('cancels the active stream when the app is unmounted', async () => {
    const api = server([conversation(firstId)])
    let signal!: AbortSignal
    api.setChat((_body, options) => {
      signal = options.signal as AbortSignal
      return new Promise<Response>((_resolve, reject) => {
        signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
      })
    })
    const root = mount()
    await ready(root)
    enter(await enterPrompt(root, 'Explain'))
    await vi.waitFor(() => expect(api.chatCalls()).toHaveLength(1))
    app!.unmount()
    app = undefined
    await nextTick()
    expect(signal.aborted).toBe(true)
    expect(api.histories.get(firstId)).toEqual([])
  })

  it('offers retry when loading history fails', async () => {
    const api = server()
    api.setListError(true)
    const root = mount()
    await vi.waitFor(() => expect(root.querySelector('[role="alert"]')?.textContent).toContain('Cannot reach'))
    api.setListError(false)
    root.querySelector<HTMLButtonElement>('.chat-error button')!.click()
    await vi.waitFor(() => expect(root.querySelector('[role="alert"]')).toBeNull())
    expect(root.querySelector('#welcome-title')).not.toBeNull()
  })

  it('keeps the latest conversation loading when an older selection is aborted', async () => {
    const api = server([conversation(firstId), conversation(secondId)])
    let resolveSecond!: (response: Response) => void
    let firstSignal: AbortSignal | null | undefined
    api.setHistory((id, signal) => {
      if (id === secondId) return new Promise<Response>((resolve) => { resolveSecond = resolve })
      firstSignal = signal
      return new Promise<Response>((_resolve, reject) => {
        signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
      })
    })
    const root = mount()
    await vi.waitFor(() => expect(firstSignal).toBeTruthy())
    root.querySelectorAll<HTMLButtonElement>('.conversation-link')[1]!.click()
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(firstSignal?.aborted).toBe(true)
    expect(root.querySelector('.history-loading')).not.toBeNull()
    resolveSecond(json([message(secondId, 'Second history')]))
    await vi.waitFor(() => expect(contents(root)).toEqual(['Second history']))
  })

  it('recovers from a timeout without saving a partial exchange', async () => {
    const api = server([conversation(firstId)])
    const root = mount()
    await ready(root)
    vi.useFakeTimers()
    api.setChat((_body, options) => new Promise((_resolve, reject) => {
      options.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
    }))
    enter(await enterPrompt(root, 'Hello'))
    await vi.advanceTimersByTimeAsync(150_000)
    await nextTick()
    expect(root.querySelector('[role="alert"]')?.textContent).toContain('timed out')
    expect(contents(root)).toEqual([])
    expect(api.histories.get(firstId)).toEqual([])
  })

  it.runIf(import.meta.env.VITE_TEST_LIVE_BACKEND === '1')('restores, renames, and deletes real persisted conversations', async () => {
    const base = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'
    const title = `History smoke ${crypto.randomUUID().slice(0, 8)}`
    const response = await fetch(`${base}/conversations`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title }),
    })
    expect(response.status).toBe(201)
    const created = await response.json()
    localStorage.setItem('local.selectedConversation', created.id)
    let removed = false
    try {
      const root = mount()
      await ready(root)
      expect(root.querySelector('h1')?.textContent).toBe(title)
      root.querySelector<HTMLButtonElement>(`[aria-label="Rename ${title}"]`)!.click()
      await nextTick()
      const input = root.querySelector<HTMLInputElement>('[aria-label="Conversation title"]')!
      const renamedTitle = `${title} renamed`
      input.value = renamedTitle
      input.dispatchEvent(new Event('input', { bubbles: true }))
      root.querySelector('.conversation-rename')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
      await vi.waitFor(() => expect(root.querySelector('h1')?.textContent).toBe(renamedTitle))
      app!.unmount()
      root.remove()
      const refreshed = mount()
      await ready(refreshed)
      expect(refreshed.querySelector('h1')?.textContent).toBe(renamedTitle)
      refreshed.querySelector<HTMLButtonElement>(`[aria-label="Delete ${renamedTitle}"]`)!.click()
      await vi.waitFor(async () => {
        const listed = await (await fetch(`${base}/conversations`)).json()
        expect(listed.some((item: Conversation) => item.id === created.id)).toBe(false)
      })
      await ready(refreshed)
      expect(refreshed.querySelector(`[aria-label="Delete ${renamedTitle}"]`)).toBeNull()
      removed = true
    } finally {
      if (!removed) await fetch(`${base}/conversations/${created.id}`, { method: 'DELETE' })
    }
  })

  it.runIf(import.meta.env.VITE_TEST_LIVE_BACKEND === '1')('sends a real POST and renders a saved reply', async () => {
    const root = mount()
    await ready(root)
    root.querySelector<HTMLButtonElement>('.new-chat-button')!.click()
    await ready(root)
    const base = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'
    const id = localStorage.getItem('local.selectedConversation')
    try {
      expect(id).toBeTruthy()
      enter(await enterPrompt(root, 'Reply briefly: What is a load balancer?'))
      await vi.waitFor(() => {
        expect(root.querySelector('.message--assistant .message-content')?.textContent?.trim()).toBeTruthy()
        expect(root.querySelector('.stop-generation')).toBeNull()
      }, { timeout: 140_000 })
      const saved = await (await fetch(`${base}/conversations/${id}/messages`)).json()
      expect(saved).toHaveLength(2)
    } finally {
      if (id) await fetch(`${base}/conversations/${id}`, { method: 'DELETE' })
    }
  }, 150_000)
})
