import type { DocumentRecord } from '../types/document'
import { ApiError, apiBaseUrl, isRecord, requestJson } from './client'

function isDocument(value: unknown): value is DocumentRecord {
  return isRecord(value) && typeof value.id === 'string' && typeof value.filename === 'string'
    && typeof value.content_type === 'string' && typeof value.size_bytes === 'number'
    && typeof value.status === 'string' && ['pending', 'processing', 'completed', 'failed'].includes(value.status)
    && typeof value.chunk_count === 'number' && (value.error === null || typeof value.error === 'string')
    && typeof value.created_at === 'string' && typeof value.updated_at === 'string'
}

export async function listDocuments(signal?: AbortSignal): Promise<DocumentRecord[]> {
  const data = await requestJson('/documents', { signal })
  if (!Array.isArray(data) || !data.every(isDocument)) throw new Error('Could not read documents.')
  return data
}

export async function getDocument(id: string, signal?: AbortSignal): Promise<DocumentRecord> {
  const data = await requestJson(`/documents/${encodeURIComponent(id)}`, { signal })
  if (!isDocument(data)) throw new Error('Could not read the document status.')
  return data
}

export async function deleteDocument(id: string, signal?: AbortSignal): Promise<void> {
  await requestJson(`/documents/${encodeURIComponent(id)}`, { method: 'DELETE', signal })
}

export function uploadDocument(
  file: File, onProgress: (percent: number) => void, signal?: AbortSignal,
): Promise<DocumentRecord> {
  // XMLHttpRequest exposes upload progress, which browser fetch does not provide.
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest()
    const abort = () => request.abort()
    const cleanup = () => signal?.removeEventListener('abort', abort)
    if (signal?.aborted) {
      reject(new DOMException('Upload cancelled.', 'AbortError'))
      return
    }
    request.open('POST', `${apiBaseUrl}/documents`)
    request.timeout = 120_000
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(Math.min(100, Math.round(event.loaded / event.total * 100)))
    }
    request.onload = () => {
      cleanup()
      let data: unknown
      try { data = JSON.parse(request.responseText) } catch { /* Handled below. */ }
      if (request.status < 200 || request.status >= 300) {
        const message = isRecord(data) && typeof data.detail === 'string'
          ? data.detail : `Upload failed (HTTP ${request.status}). Please try again.`
        reject(new ApiError(request.status, message))
      } else if (!isDocument(data)) {
        reject(new Error('The server returned an invalid document. Refresh the list before trying again.'))
      } else {
        onProgress(100)
        resolve(data)
      }
    }
    request.onerror = () => {
      cleanup()
      reject(new Error('Cannot reach the server. Check that the backend is running.'))
    }
    request.ontimeout = () => {
      cleanup()
      reject(new Error('Upload timed out. Refresh the document list before trying again.'))
    }
    request.onabort = () => {
      cleanup()
      reject(new DOMException('Upload cancelled.', 'AbortError'))
    }
    signal?.addEventListener('abort', abort, { once: true })
    const body = new FormData()
    body.append('file', file)
    try {
      request.send(body)
    } catch (cause) {
      cleanup()
      reject(cause)
    }
  })
}
