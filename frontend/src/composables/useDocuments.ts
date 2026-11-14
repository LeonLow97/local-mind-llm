import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import * as api from '../api/documents'
import type { DocumentRecord } from '../types/document'

export function useDocuments() {
  const documents = ref<DocumentRecord[]>([])
  const isLoading = ref(true)
  const isUploading = ref(false)
  const uploadProgress = ref(0)
  const deletingIds = ref(new Set<string>())
  const actionError = ref('')
  const listError = ref('')
  const error = computed(() => actionError.value || listError.value)
  const isRefreshing = ref(false)
  const refreshMessage = ref('')
  let pollTimer: ReturnType<typeof setTimeout> | undefined
  let refreshFeedbackTimer: ReturnType<typeof setTimeout> | undefined
  let listRequest: AbortController | null = null
  let manualRefreshRequest: AbortController | null = null
  let uploadRequest: AbortController | null = null
  const deleteRequests = new Set<AbortController>()
  let disposed = false

  function scheduleRefresh(delay = 2000) {
    clearTimeout(pollTimer)
    if (!disposed && documents.value.some((item) => item.status === 'pending' || item.status === 'processing')) {
      pollTimer = setTimeout(() => void loadDocuments(), delay)
    }
  }

  function showError(cause: unknown, fromList = false) {
    if (!disposed) {
      const target = fromList ? listError : actionError
      target.value = cause instanceof Error ? cause.message : 'Something went wrong. Please try again.'
    }
  }

  function clearErrors() {
    actionError.value = ''
    listError.value = ''
  }

  async function loadDocuments(showFeedback = false) {
    if (disposed) return
    clearTimeout(pollTimer)
    if (showFeedback) {
      clearTimeout(refreshFeedbackTimer)
      clearErrors()
      isRefreshing.value = true
      refreshMessage.value = 'Refreshing document list…'
    }
    listRequest?.abort()
    const controller = new AbortController()
    listRequest = controller
    if (showFeedback) manualRefreshRequest = controller
    let refreshed = false
    try {
      const items = await api.listDocuments(controller.signal)
      if (disposed || controller.signal.aborted) return
      documents.value = items
      listError.value = ''
      refreshed = true
    } catch (cause) {
      if (!controller.signal.aborted) {
        showError(cause, true)
        if (showFeedback) refreshMessage.value = ''
      }
    } finally {
      if (listRequest === controller && !disposed) {
        isLoading.value = false
        scheduleRefresh(refreshed ? 2000 : 5000)
      }
      if (manualRefreshRequest === controller && !disposed) {
        manualRefreshRequest = null
        isRefreshing.value = false
        if (refreshed) {
          refreshMessage.value = 'Document list refreshed.'
          refreshFeedbackTimer = setTimeout(() => { refreshMessage.value = '' }, 3500)
        } else refreshMessage.value = ''
      }
    }
  }

  async function uploadDocument(file: File): Promise<boolean> {
    if (isUploading.value || disposed) return false
    clearErrors()
    if (!/\.(pdf|txt|md|markdown)$/i.test(file.name)) {
      actionError.value = 'Choose a PDF, TXT, or Markdown file.'
      return false
    }
    if (!file.size) {
      actionError.value = 'The file is empty.'
      return false
    }
    isUploading.value = true
    uploadProgress.value = 0
    const controller = new AbortController()
    uploadRequest = controller
    try {
      const item = await api.uploadDocument(file, (percent) => {
        if (!disposed) uploadProgress.value = percent
      }, controller.signal)
      if (disposed) return false
      // An older poll must not replace a newly accepted upload.
      listRequest?.abort()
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
      uploadRequest = null
    }
  }

  async function deleteDocument(id: string) {
    if (deletingIds.value.has(id) || disposed) return
    clearErrors()
    deletingIds.value.add(id)
    const controller = new AbortController()
    deleteRequests.add(controller)
    try {
      await api.deleteDocument(id, controller.signal)
      if (disposed) return
      listRequest?.abort()
      documents.value = documents.value.filter((item) => item.id !== id)
      scheduleRefresh()
    } catch (cause) {
      if (!controller.signal.aborted) {
        showError(cause)
        await loadDocuments()
      }
    } finally {
      if (!disposed) deletingIds.value.delete(id)
      deleteRequests.delete(controller)
    }
  }

  function refreshDocuments() {
    clearErrors()
    void loadDocuments(true)
  }

  onMounted(loadDocuments)
  onBeforeUnmount(() => {
    disposed = true
    clearTimeout(pollTimer)
    clearTimeout(refreshFeedbackTimer)
    listRequest?.abort()
    uploadRequest?.abort()
    deleteRequests.forEach((controller) => controller.abort())
  })

  return {
    documents, isLoading, isUploading, uploadProgress, deletingIds, error,
    isRefreshing, refreshMessage, uploadDocument, deleteDocument, refreshDocuments,
  }
}
