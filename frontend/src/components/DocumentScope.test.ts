import { createApp, defineComponent, nextTick, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import DocumentScope from './DocumentScope.vue'
import * as api from '../api/documents'

vi.mock('../api/documents', () => ({ listDocuments: vi.fn() }))
let app: ReturnType<typeof createApp> | undefined
let selected = ref<string[] | null>(null)
const document = (id: string, status = 'completed') => ({
  id, filename: `${id}.md`, status, size_bytes: 10, content_type: 'text/markdown',
  chunk_count: 1, error: null, created_at: '2026-11-14T00:00:00Z', updated_at: '2026-11-14T00:00:00Z',
})

async function flush() { await nextTick(); await nextTick(); await nextTick() }
async function mount(disabled = false) {
  selected = ref<string[] | null>(null)
  const root = window.document.createElement('div')
  window.document.body.append(root)
  app = createApp(defineComponent({
    components: { DocumentScope }, setup: () => ({ selected, disabled }),
    template: '<DocumentScope v-model="selected" :disabled="disabled" />',
  }))
  app.mount(root)
  const details = root.querySelector('details')!
  details.open = true
  await vi.waitFor(() => expect(api.listDocuments).toHaveBeenCalled())
  await flush()
  return root
}
function choose(root: HTMLElement, index: number) {
  root.querySelectorAll<HTMLInputElement>('input[type="radio"]')[index]!.click()
}

beforeEach(() => vi.mocked(api.listDocuments).mockResolvedValue([document('first'), document('second'), document('failed', 'failed')] as Awaited<ReturnType<typeof api.listDocuments>>))
afterEach(() => { app?.unmount(); app = undefined; window.document.body.replaceChildren(); vi.resetAllMocks() })

describe('document scope picker', () => {
  it('defaults to all ready files and sends only explicitly checked document IDs', async () => {
    const root = await mount()
    expect(selected.value).toBeNull()
    choose(root, 1)
    await flush()
    const files = root.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')
    expect(files).toHaveLength(2)
    expect(root.textContent).not.toContain('failed.md')
    files[0]!.click()
    await flush()
    expect(selected.value).toEqual(['first'])
    files[1]!.click()
    await flush()
    expect(selected.value).toEqual(['first', 'second'])
    files[0]!.click()
    await flush()
    expect(selected.value).toEqual(['second'])
    choose(root, 2)
    await flush()
    expect(selected.value).toEqual([])
    expect(root.querySelector('summary')?.textContent).toContain('No documents')
    choose(root, 0)
    await flush()
    expect(selected.value).toBeNull()
  })

  it('does not broaden an empty chosen scope and surfaces list failures', async () => {
    vi.mocked(api.listDocuments).mockRejectedValueOnce(new Error('Cannot reach the server.'))
    const root = await mount()
    choose(root, 1)
    await flush()
    expect(selected.value).toEqual([])
    expect(root.querySelector('[role="alert"]')?.textContent).toContain('Cannot reach')
    vi.mocked(api.listDocuments).mockResolvedValue([])
    root.querySelector<HTMLButtonElement>('button')!.click()
    await flush()
    expect(root.textContent).toContain('No ready documents.')
  })

  it('locks the document scope during generation', async () => {
    const root = await mount(true)
    expect(root.querySelector('fieldset')?.disabled).toBe(true)
    choose(root, 2)
    await flush()
    expect(selected.value).toBeNull()
  })

  it('removes deleted selected IDs without broadening the retrieval scope', async () => {
    const root = await mount()
    choose(root, 1)
    await flush()
    root.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click()
    expect(selected.value).toEqual(['first'])
    vi.mocked(api.listDocuments).mockResolvedValue([])
    root.querySelector('details')!.dispatchEvent(new Event('toggle'))
    await flush()
    expect(selected.value).toEqual([])
    expect(root.querySelector('summary')?.textContent).toContain('0 documents selected')
    expect(root.querySelector('[role="status"]')?.textContent).toContain('removed from your selection')
  })
})
