export type DocumentStatus = 'pending' | 'processing' | 'completed' | 'failed'

export interface DocumentRecord {
  id: string
  filename: string
  content_type: string
  size_bytes: number
  status: DocumentStatus
  chunk_count: number
  error: string | null
  created_at: string
  updated_at: string
}
