import { afterEach, describe, expect, it, vi } from 'vitest'
import { listModels } from './models'

afterEach(() => vi.unstubAllGlobals())

describe('model discovery API', () => {
  it('reads model names and statuses dynamically', async () => {
    const catalog = { default_model: 'custom:latest', models: [{ name: 'custom:latest', installed: true, loaded: false }] }
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(catalog)))
    vi.stubGlobal('fetch', fetch)
    await expect(listModels()).resolves.toEqual(catalog)
    expect(fetch).toHaveBeenCalledWith('http://127.0.0.1:8000/models', expect.objectContaining({ signal: expect.any(AbortSignal) }))
  })

  it.each([{}, [], { models: [] }, { default_model: 'chat', models: [{ name: 'chat', installed: true }] },
    { default_model: 'chat', models: [{ name: '', installed: true, loaded: false }] },
  ])('rejects malformed model lists', async (data) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(data))))
    await expect(listModels()).rejects.toThrow('invalid model list')
  })
})
