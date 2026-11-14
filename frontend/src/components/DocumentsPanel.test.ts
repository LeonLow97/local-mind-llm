import { createApp, nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import DocumentsPanel from './DocumentsPanel.vue'
import * as api from '../api/documents'
import type { DocumentRecord } from '../types/document'

vi.mock('../api/documents', () => ({ listDocuments: vi.fn(), uploadDocument: vi.fn(), deleteDocument: vi.fn() }))
let app: ReturnType<typeof createApp> | undefined
const now = '2026-11-14T01:00:00Z'
function record(overrides: Partial<DocumentRecord> = {}): DocumentRecord {
  return {
    id: 'document-id', filename: 'architecture.md', content_type: 'text/markdown', size_bytes: 100,
    status: 'completed', chunk_count: 2, error: null, created_at: now, updated_at: now, ...overrides,
  }
}

async function flush() { await nextTick(); await nextTick(); await nextTick() }
async function mount() {
  const root = document.createElement('div')
  document.body.append(root)
  app = createApp(DocumentsPanel)
  app.mount(root)
  await flush()
  return root
}
async function choose(root: HTMLElement, file = new File(['# Architecture'], 'architecture.md', { type: 'text/markdown' })) {
  const input = root.querySelector<HTMLInputElement>('input[type="file"]')!
  Object.defineProperty(input, 'files', { value: [file], configurable: true })
  input.dispatchEvent(new Event('change', { bubbles: true }))
  await nextTick()
  return file
}
function submit(root: HTMLElement) {
  root.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
}
beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(api.listDocuments).mockResolvedValue([])
  vi.mocked(api.deleteDocument).mockResolvedValue()
})
afterEach(() => {
  app?.unmount()
  app = undefined
  document.body.replaceChildren()
  vi.useRealTimers()
})

describe('documents panel', () => {
  it('loads filenames, upload dates, status, and processing errors', async () => {
    vi.mocked(api.listDocuments).mockResolvedValue([
      record(), record({ id: 'failed', filename: 'broken.pdf', status: 'failed', error: 'No readable text found.' }),
    ])
    const root = await mount()
    expect(root.querySelectorAll('.document-card')).toHaveLength(2)
    expect(root.querySelector('time')?.getAttribute('datetime')).toBe(now)
    expect(root.textContent).toContain('Ready')
    expect(root.textContent).toContain('2 chunks indexed')
    expect(root.textContent).toContain('No readable text found.')
  })

  it('shows upload progress and polls until indexing completes', async () => {
    vi.useFakeTimers()
    const root = await mount()
    let complete!: (item: DocumentRecord) => void
    let progress!: (percent: number) => void
    vi.mocked(api.uploadDocument).mockImplementation((_file, onProgress) => {
      progress = onProgress
      return new Promise((resolve) => { complete = resolve })
    })
    const file = await choose(root)
    submit(root)
    await nextTick()
    progress(45)
    await nextTick()
    expect(root.querySelector('progress')?.value).toBe(45)
    expect(root.textContent).toContain('Uploading 45%')
    expect(root.querySelector<HTMLButtonElement>('button[type="submit"]')?.disabled).toBe(true)
    complete(record({ status: 'pending', chunk_count: 0 }))
    await flush()
    expect(api.uploadDocument).toHaveBeenCalledWith(file, expect.any(Function), expect.any(AbortSignal))
    expect(root.textContent).toContain('Pending')
    vi.mocked(api.listDocuments).mockResolvedValueOnce([record({ status: 'processing', chunk_count: 0 })])
    await vi.advanceTimersByTimeAsync(2000)
    expect(root.textContent).toContain('Processing')
    vi.mocked(api.listDocuments).mockResolvedValueOnce([record()])
    await vi.advanceTimersByTimeAsync(2000)
    expect(root.textContent).toContain('Ready')
    const calls = vi.mocked(api.listDocuments).mock.calls.length
    await vi.advanceTimersByTimeAsync(10_000)
    expect(api.listDocuments).toHaveBeenCalledTimes(calls)
  })

  it('rejects unsupported and empty files before upload', async () => {
    const root = await mount()
    for (const [file, message] of [
      [new File([], 'empty.txt'), 'The file is empty.'],
      [new File(['image'], 'image.png'), 'Choose a PDF, TXT, or Markdown file.'],
    ] as const) {
      await choose(root, file)
      submit(root)
      await flush()
      expect(root.querySelector('[role="alert"]')?.textContent).toBe(message)
    }
    expect(api.uploadDocument).not.toHaveBeenCalled()
  })

  it('shows upload errors and allows another attempt', async () => {
    const root = await mount()
    vi.mocked(api.uploadDocument).mockRejectedValue(new Error('The file exceeds the upload size limit.'))
    await choose(root)
    submit(root)
    await flush()
    expect(root.querySelector('[role="alert"]')?.textContent).toContain('size limit')
    expect(root.querySelector<HTMLButtonElement>('button[type="submit"]')?.disabled).toBe(false)
    vi.mocked(api.uploadDocument).mockResolvedValue(record())
    submit(root)
    await flush()
    expect(root.querySelector('[role="alert"]')).toBeNull()
    expect(root.textContent).toContain('Ready')
  })

  it('deletes only the selected document', async () => {
    vi.mocked(api.listDocuments).mockResolvedValue([record(), record({ id: 'other', filename: 'other.txt' })])
    const root = await mount()
    root.querySelector<HTMLButtonElement>('[aria-label="Delete document architecture.md"]')!.click()
    await flush()
    expect(api.deleteDocument).toHaveBeenCalledWith('document-id', expect.any(AbortSignal))
    expect(root.querySelectorAll('.document-card')).toHaveLength(1)
    expect(root.querySelector('.document-card')?.textContent).toContain('other.txt')
  })

  it('retains failed deletions and shows the error', async () => {
    vi.mocked(api.listDocuments).mockResolvedValue([record()])
    vi.mocked(api.deleteDocument).mockRejectedValue(new Error('Could not delete the document.'))
    const root = await mount()
    root.querySelector<HTMLButtonElement>('.document-delete')!.click()
    await flush()
    expect(root.querySelector('[role="alert"]')?.textContent).toContain('Could not delete')
    expect(root.querySelectorAll('.document-card')).toHaveLength(1)
  })

  it('retries a failed list request', async () => {
    vi.mocked(api.listDocuments).mockRejectedValueOnce(new Error('Cannot reach the server.'))
    const root = await mount()
    expect(root.querySelector('[role="alert"]')?.textContent).toContain('Cannot reach')
    vi.mocked(api.listDocuments).mockResolvedValue([record()])
    root.querySelector<HTMLButtonElement>('.document-error button')!.click()
    await flush()
    expect(root.querySelector('[role="alert"]')).toBeNull()
    expect(root.querySelectorAll('.document-card')).toHaveLength(1)
  })

  it('confirms refresh and expires its feedback while processing continues to poll', async () => {
    vi.useFakeTimers()
    vi.mocked(api.listDocuments).mockResolvedValue([record({ status: 'processing' })])
    const root = await mount()
    let finish!: (items: DocumentRecord[]) => void
    vi.mocked(api.listDocuments).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
    root.querySelector<HTMLButtonElement>('.refresh-button')!.click()
    await nextTick()
    expect(root.querySelector('.refresh-button')?.textContent).toContain('Refreshing')
    finish([record({ status: 'processing' })])
    await flush()
    expect(root.querySelector('.refresh-feedback')?.textContent).toContain('Document list refreshed.')
    await vi.advanceTimersByTimeAsync(2000)
    expect(api.listDocuments).toHaveBeenCalledTimes(3)
    await vi.advanceTimersByTimeAsync(1500)
    await flush()
    expect(root.querySelector('.refresh-feedback')).toBeNull()
  })

  it('recovers automatic polling after a temporary list failure', async () => {
    vi.useFakeTimers()
    vi.mocked(api.listDocuments).mockResolvedValueOnce([record({ status: 'processing' })])
    const root = await mount()
    vi.mocked(api.listDocuments).mockRejectedValueOnce(new Error('Temporary network failure'))
    await vi.advanceTimersByTimeAsync(2000)
    expect(root.querySelector('[role="alert"]')?.textContent).toContain('Temporary network failure')
    vi.mocked(api.listDocuments).mockResolvedValueOnce([record()])
    await vi.advanceTimersByTimeAsync(5000)
    expect(root.querySelector('[role="alert"]')).toBeNull()
    expect(root.querySelector('.document-status--completed')).not.toBeNull()
  })

  it('aborts uploads and stops polling when closed', async () => {
    vi.useFakeTimers()
    vi.mocked(api.listDocuments).mockResolvedValue([record({ status: 'processing' })])
    const root = await mount()
    let uploadSignal: AbortSignal | undefined
    vi.mocked(api.uploadDocument).mockImplementation((_file, _progress, signal) => {
      uploadSignal = signal
      return new Promise((_resolve, reject) => signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError'))))
    })
    await choose(root)
    submit(root)
    await nextTick()
    app!.unmount()
    app = undefined
    expect(uploadSignal?.aborted).toBe(true)
    const calls = vi.mocked(api.listDocuments).mock.calls.length
    await vi.advanceTimersByTimeAsync(5000)
    expect(api.listDocuments).toHaveBeenCalledTimes(calls)
  })
})
