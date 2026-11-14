import { createApp, nextTick } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ChatComposer from './ChatComposer.vue'

let app: ReturnType<typeof createApp> | undefined
afterEach(() => { app?.unmount(); app = undefined; document.body.replaceChildren() })

async function mountComposer() {
  const onSend = vi.fn()
  const root = document.createElement('div')
  document.body.append(root)
  app = createApp(ChatComposer, { loading: false, onSend })
  app.mount(root)
  const textarea = root.querySelector('textarea')!
  textarea.value = '你好'
  textarea.dispatchEvent(new Event('input', { bubbles: true }))
  await nextTick()
  return { textarea, onSend }
}

function composition(textarea: HTMLTextAreaElement, type: 'compositionstart' | 'compositionend', time: number) {
  const event = new CompositionEvent(type, { bubbles: true })
  Object.defineProperty(event, 'timeStamp', { value: time })
  textarea.dispatchEvent(event)
}

function enter(textarea: HTMLTextAreaElement, time: number) {
  const event = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })
  Object.defineProperty(event, 'timeStamp', { value: time })
  textarea.dispatchEvent(event)
}

describe('chat composer IME input', () => {
  it('does not send while composition is active when the browser omits isComposing', async () => {
    const { textarea, onSend } = await mountComposer()
    composition(textarea, 'compositionstart', 100)
    enter(textarea, 150)
    expect(onSend).not.toHaveBeenCalled()
    composition(textarea, 'compositionend', 200)
    enter(textarea, 300)
    expect(onSend).toHaveBeenCalledExactlyOnceWith('你好')
  })

  it.each([195, 205])('ignores a confirming Enter dispatched near compositionend at %i ms', async (time) => {
    const { textarea, onSend } = await mountComposer()
    composition(textarea, 'compositionstart', 100)
    composition(textarea, 'compositionend', 200)
    enter(textarea, time)
    expect(onSend).not.toHaveBeenCalled()
    enter(textarea, 300)
    expect(onSend).toHaveBeenCalledExactlyOnceWith('你好')
  })
})
