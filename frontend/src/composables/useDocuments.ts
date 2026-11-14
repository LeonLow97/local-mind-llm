import { onBeforeUnmount, onMounted, ref } from 'vue'
import * as api from '../api/documents'
import type { DocumentRecord } from '../types/document'

export function useDocuments() {
  const documents = ref<DocumentRecord[]>([])
  const isLoading = ref(true)
  const isUploading = ref(false)
  const uploadProgress = ref(0)
  const deletingIds = ref(new Set<string>())
  const error = ref('')
  let timer: ReturnType<typeof setTimeout> | undefined
  let reading: AbortController | null = null
  let uploading: AbortController | null = null
  const deleting = new Set<AbortController>()
  let disposed = false

  function scheduleRefresh() {
    clearTimeout(timer)
    if (!disposed && documents.value.some((item) => item.status === 'pending' || item.status === 'processing')) {
      timer = setTimeout(() => void refresh(), 2000)
    }
  }

  function showError(cause: unknown) {
    if (!disposed) error.value = cause instanceof Error ? cause.message : 'Something went wrong. Please try again.'
  }

  async function refresh() {
    if (disposed) return
    clearTimeout(timer)
    reading?.abort()
    const controller = new AbortController()
    reading = controller
    try {
      const items = await api.listDocuments(controller.signal)
      if (disposed || controller.signal.aborted) return
      documents.value = items
      scheduleRefresh()
    } catch (cause) {
      if (!controller.signal.aborted) showError(cause)
    } finally {
      if (reading === controller && !disposed) isLoading.value = false
    }
  }

  async function upload(file: File): Promise<boolean> {
    if (isUploading.value || disposed) return false
    error.value = ''
    if (!/\.(pdf|txt|md|markdown)$/i.test(file.name)) {
      error.value = 'Choose a PDF, TXT, or Markdown file.'
      return false
    }
    if (!file.size) {
      error.value = 'The file is empty.'
      return false
    }
    isUploading.value = true
    uploadProgress.value = 0
    const controller = new AbortController()
    uploading = controller
    try {
      const item = await api.uploadDocument(file, (percent) => {
        if (!disposed) uploadProgress.value = percent
      }, controller.signal)
      if (disposed) return false
      // An older poll must not replace a newly accepted upload.
      reading?.abort()
      documents.value = [item, ...documents.value.filter((document) => document.id !== item.id)]
      scheduleRefresh()
      return true
    } catch (cause) {
      if (!controller.signal.aborted) showError(cause)
      return false
    } finally {
      if (!disposed) {
        isUploading.value = false
        isLoading.value = false
      }
      uploading = null
    }
  }

  async function remove(id: string) {
    if (deletingIds.value.has(id) || disposed) return
    error.value = ''
    deletingIds.value.add(id)
    const controller = new AbortController()
    deleting.add(controller)
    try {
      await api.deleteDocument(id, controller.signal)
      if (disposed) return
      reading?.abort()
      documents.value = documents.value.filter((item) => item.id !== id)
      scheduleRefresh()
    } catch (cause) {
      if (!controller.signal.aborted) {
        showError(cause)
        await refresh()
      }
    } finally {
      if (!disposed) deletingIds.value.delete(id)
      deleting.delete(controller)
    }
  }

  function retry() {
    error.value = ''
    void refresh()
  }

  onMounted(refresh)
  onBeforeUnmount(() => {
    disposed = true
    clearTimeout(timer)
    reading?.abort()
    uploading?.abort()
    deleting.forEach((controller) => controller.abort())
  })

  return { documents, isLoading, isUploading, uploadProgress, deletingIds, error, upload, remove, retry }
}
