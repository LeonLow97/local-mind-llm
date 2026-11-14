import { createApp } from 'vue'
import { afterEach, describe, expect, it } from 'vitest'
import ChatMessage from './ChatMessage.vue'
import type { ChatMessage as Message } from '../types/chat'

let app: ReturnType<typeof createApp> | undefined

function mount(content: string, role: Message['role'] = 'assistant') {
  const root = document.createElement('div')
  document.body.append(root)
  app = createApp(ChatMessage, {
    message: {
      id: 'message-id', conversation_id: 'conversation-id', role, content,
      created_at: '2026-01-01T00:00:00Z',
    },
  })
  app.mount(root)
  return root
}

afterEach(() => {
  app?.unmount()
  app = undefined
  document.body.replaceChildren()
})

describe('chat message Markdown', () => {
  it('renders assistant headings, formatting, lists, links, and code', () => {
    const root = mount([
      '## Load balancing',
      '',
      '**Distribute** traffic with *multiple* servers using `round_robin`.',
      '',
      '- First server',
      '- Second server',
      '',
      '1. Receive a request',
      '2. Select a server',
      '',
      '> Keep servers healthy.',
      '',
      '[Read more](https://example.com/docs)',
      '',
      '```python',
      'print("<server>")',
      '```',
    ].join('\n'))
    expect(root.querySelector('h2')?.textContent).toBe('Load balancing')
    expect(root.querySelector('strong')?.textContent).toBe('Distribute')
    expect(root.querySelector('em')?.textContent).toBe('multiple')
    expect(root.querySelector('p code')?.textContent).toBe('round_robin')
    expect(root.querySelectorAll('ul li')).toHaveLength(2)
    expect(root.querySelectorAll('ol li')).toHaveLength(2)
    expect(root.querySelector('blockquote')?.textContent?.trim()).toBe('Keep servers healthy.')
    const link = root.querySelector('a')!
    expect(link.href).toBe('https://example.com/docs')
    expect(link.target).toBe('_blank')
    expect(link.rel).toBe('noopener noreferrer')
    expect(root.querySelector('pre code')?.textContent).toBe('print("<server>")\n')
    expect(root.querySelector('pre')?.tabIndex).toBe(0)
    expect(root.querySelector('server')).toBeNull()
  })

  it('renders tables in a keyboard accessible scroll container', () => {
    const root = mount('| Server | Status |\n| --- | --- |\n| API | Healthy |')
    const region = root.querySelector('.markdown-table')!
    expect(region.getAttribute('role')).toBe('region')
    expect(region.getAttribute('tabindex')).toBe('0')
    expect(region.querySelectorAll('th')).toHaveLength(2)
    expect(region.querySelector('td')?.textContent).toBe('API')
  })

  it('keeps user prompts as literal text', () => {
    const content = '## Keep **this** literal\n<script>alert("example")</script>'
    const root = mount(content, 'user')
    expect(root.querySelector('.message-content')?.textContent).toBe(content)
    expect(root.querySelector('h2, strong, script')).toBeNull()
  })

  it('escapes HTML and rejects unsafe links without loading remote images', () => {
    const root = mount([
      '<script>alert("unsafe")</script>',
      '<img src="https://example.com/track" onerror="alert(1)">',
      '<iframe src="https://example.com"></iframe>',
      '',
      '[Unsafe](javascript:alert(1))',
      '[Data](data:text/html,unsafe)',
      '![Remote image](https://example.com/track)',
    ].join('\n'))
    expect(root.querySelector('script, img, iframe')).toBeNull()
    for (const link of root.querySelectorAll('a')) {
      expect(link.href).toMatch(/^https:\/\//)
      expect(['Unsafe', 'Data']).not.toContain(link.textContent)
    }
    expect(root.querySelector('.message-content')?.textContent).toContain('<script>')
  })
})
