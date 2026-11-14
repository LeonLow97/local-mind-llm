import { createApp, nextTick, reactive } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ChatHistory from './ChatHistory.vue'
import type { ChatMessage } from '../types/chat'

let app: ReturnType<typeof createApp> | undefined
afterEach(() => { app?.unmount(); app = undefined; document.body.replaceChildren() })

describe('chat history scrolling', () => {
  it('lets readers scroll up during generation and follows a newly sent message', async () => {
    let resized!: ResizeObserverCallback
    vi.stubGlobal('ResizeObserver', class {
      constructor(callback: ResizeObserverCallback) { resized = callback }
      observe() {}
      disconnect() {}
    })
    const messages = reactive<ChatMessage[]>([{
      id: 'first', conversation_id: 'chat', role: 'assistant', content: 'Answer', created_at: '',
    }])
    const root = document.createElement('div')
    document.body.append(root)
    app = createApp(ChatHistory, { messages, loading: true })
    app.mount(root)
    const history = root.querySelector<HTMLElement>('.chat-history')!
    Object.defineProperties(history, { scrollHeight: { value: 2000 }, clientHeight: { value: 500 } })
    history.scrollTop = 100
    history.dispatchEvent(new Event('scroll'))
    resized([], {} as ResizeObserver)
    expect(history.scrollTop).toBe(100)
    messages.push({ id: 'second', conversation_id: 'chat', role: 'user', content: 'Next question', created_at: '' })
    await nextTick()
    expect(history.scrollTop).toBe(2000)
  })
})
