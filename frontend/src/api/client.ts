export const apiBaseUrl = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/+$/, '')

export class ApiError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message)
    this.name = 'ApiError'
  }
}

export async function requestResponse(path: string, options: RequestInit = {}): Promise<Response> {
  let response: Response
  try {
    response = await fetch(`${apiBaseUrl}${path}`, options)
  } catch (cause) {
    if (options.signal?.aborted) throw cause
    throw new Error('Cannot reach the server. Check that the backend is running.')
  }
  if (!response.ok) {
    let message = `Request failed (HTTP ${response.status}). Please try again.`
    try {
      const data = await response.json()
      if (typeof data?.detail === 'string') message = data.detail
    } catch { /* The proxy may return an HTML error page. */ }
    throw new ApiError(response.status, message)
  }
  return response
}

export async function requestJson(path: string, options: RequestInit = {}): Promise<unknown> {
  const response = await requestResponse(path, options)
  if (response.status === 204) return undefined
  try {
    return await response.json()
  } catch {
    throw new Error('The server returned an invalid reply.')
  }
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}
