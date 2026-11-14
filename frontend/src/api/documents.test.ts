import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from './client'
import { getDocument, listDocuments, uploadDocument } from './documents'

const record = {
  id: 'document-id', filename: 'notes.txt', content_type: 'text/plain', size_bytes: 5,
  status: 'pending', chunk_count: 0, error: null, created_at: '2026-11-14T00:00:00Z', updated_at: '2026-11-14T00:00:00Z',
}
class UploadRequest {
  static last: UploadRequest
  upload = { onprogress: undefined as ((event: { loaded: number; total: number; lengthComputable: boolean }) => void) | undefined }
  onload?: () => void
  onerror?: () => void
  ontimeout?: () => void
  onabort?: () => void
  timeout = 0
  status = 202
  responseText = JSON.stringify(record)
  open = vi.fn()
  send = vi.fn<(body: FormData) => void>()
  abort = vi.fn(() => this.onabort?.())
  constructor() { UploadRequest.last = this }
}
beforeEach(() => vi.stubGlobal('XMLHttpRequest', UploadRequest))

describe('document HTTP API', () => {
  it('sends multipart data and reports upload progress', async () => {
    const progress = vi.fn()
    const result = uploadDocument(new File(['hello'], 'notes.txt'), progress)
    const request = UploadRequest.last
    expect(request.open).toHaveBeenCalledWith('POST', expect.stringMatching(/\/documents$/))
    expect(request.send.mock.calls[0]![0].get('file')).toBeInstanceOf(File)
    request.upload.onprogress?.({ loaded: 2, total: 5, lengthComputable: true })
    expect(progress).toHaveBeenCalledWith(40)
    request.onload?.()
    await expect(result).resolves.toEqual(record)
    expect(progress).toHaveBeenLastCalledWith(100)
  })
  it('handles HTTP errors and malformed replies', async () => {
    const failed = uploadDocument(new File(['hello'], 'notes.txt'), vi.fn())
    UploadRequest.last.status = 413
    UploadRequest.last.responseText = JSON.stringify({ detail: 'The file exceeds the upload size limit.' })
    UploadRequest.last.onload?.()
    await expect(failed).rejects.toMatchObject({ status: 413, message: 'The file exceeds the upload size limit.' })
    const malformed = uploadDocument(new File(['hello'], 'notes.txt'), vi.fn())
    UploadRequest.last.responseText = '{}'
    UploadRequest.last.onload?.()
    await expect(malformed).rejects.toThrow('invalid document')
  })
  it('handles network failures and timeouts', async () => {
    const network = uploadDocument(new File(['hello'], 'notes.txt'), vi.fn())
    UploadRequest.last.onerror?.()
    await expect(network).rejects.toThrow('Cannot reach the server')
    const timeout = uploadDocument(new File(['hello'], 'notes.txt'), vi.fn())
    UploadRequest.last.ontimeout?.()
    await expect(timeout).rejects.toThrow('Upload timed out')
  })
  it('aborts uploads and removes the abort listener', async () => {
    const controller = new AbortController()
    const remove = vi.spyOn(controller.signal, 'removeEventListener')
    const result = uploadDocument(new File(['hello'], 'notes.txt'), vi.fn(), controller.signal)
    controller.abort()
    await expect(result).rejects.toMatchObject({ name: 'AbortError' })
    expect(UploadRequest.last.abort).toHaveBeenCalledOnce()
    expect(remove).toHaveBeenCalledWith('abort', expect.any(Function))
  })
  it('does not open an already cancelled request', async () => {
    const controller = new AbortController()
    controller.abort()
    await expect(uploadDocument(new File(['hello'], 'notes.txt'), vi.fn(), controller.signal)).rejects.toMatchObject({ name: 'AbortError' })
    expect(UploadRequest.last.open).not.toHaveBeenCalled()
  })
  it('validates document list and status replies', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response(JSON.stringify([record])))
      .mockResolvedValueOnce(new Response(JSON.stringify(record)))
      .mockResolvedValueOnce(new Response(JSON.stringify([{ id: 'bad' }])))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: 'Document not found.' }), { status: 404 })))
    await expect(listDocuments()).resolves.toEqual([record])
    await expect(getDocument('document-id')).resolves.toEqual(record)
    await expect(listDocuments()).rejects.toThrow('Could not read documents')
    await expect(getDocument('missing')).rejects.toBeInstanceOf(ApiError)
  })
})
