import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { listModels } from '../api/models'
import type { ChatModel } from '../types/model'

const selectionKey = 'local.selectedModel'

export function useModels() {
  const models = ref<ChatModel[]>([])
  const selectedModel = ref('')
  const loading = ref(true)
  const error = ref('')
  let request: AbortController | null = null
  let disposed = false

  const currentModel = computed(() => models.value.find((model) => model.name === selectedModel.value && model.installed))
  const ready = computed(() => Boolean(currentModel.value) && !loading.value && !error.value)

  async function refresh() {
    request?.abort()
    const controller = new AbortController()
    request = controller
    loading.value = true
    error.value = ''
    try {
      const catalog = await listModels(controller.signal)
      if (disposed || controller.signal.aborted) return
      models.value = catalog.models.filter((model) => model.installed)
      if (!selectedModel.value) {
        selectedModel.value = models.value.find((model) => model.name === catalog.default_model)?.name
          ?? models.value[0]?.name ?? ''
      }
    } catch (cause) {
      if (!disposed && !controller.signal.aborted) {
        error.value = cause instanceof Error ? cause.message : 'Could not load models. Please try again.'
      }
    } finally {
      if (!disposed && request === controller) loading.value = false
    }
  }

  watch(selectedModel, (name) => {
    try {
      if (name) localStorage.setItem(selectionKey, name)
      else localStorage.removeItem(selectionKey)
    } catch { /* Model selection still works without browser storage. */ }
  })

  onMounted(() => {
    try { selectedModel.value = localStorage.getItem(selectionKey) ?? '' } catch { /* Use the backend default. */ }
    void refresh()
  })

  onBeforeUnmount(() => {
    disposed = true
    request?.abort()
  })

  return { models, selectedModel, currentModel, loading, error, ready, refresh }
}
