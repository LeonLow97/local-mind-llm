import { afterEach, describe, expect, it, vi } from 'vitest'
import { requestJson } from './client'

afterEach(() => vi.useRealTimers())

describe('JSON request lifecycle', () => {
  it('bounds stalled requests and forwards caller cancellation', async () => {
    vi.useFakeTimers()
    vi.stubGlobal('fetch', vi.fn((_url, options: RequestInit) => new Promise((_resolve, reject) => {
      options.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
    })))
    const timedOut = expect(requestJson('/conversations')).rejects.toThrow('Request timed out')
    await vi.advanceTimersByTimeAsync(30_000)
    await timedOut
    const controller = new AbortController()
    const cancelled = expect(requestJson('/conversations', { signal: controller.signal })).rejects.toMatchObject({ name: 'AbortError' })
    controller.abort()
    await cancelled
    expect(vi.getTimerCount()).toBe(0)
  })
})
