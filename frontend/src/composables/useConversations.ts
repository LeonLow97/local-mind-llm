import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef } from 'vue'
import { streamReply } from '../api/chat'
import * as api from '../api/conversations'
import { ApiError } from '../api/client'
import type { ChatMessage, Conversation } from '../types/chat'

const selectionKey = 'local.selectedConversation'
type RetryAction = (documentIds?: string[] | null, model?: string) => Promise<void>

export function useConversations() {
  const conversations = ref<Conversation[]>([])
  const messages = ref<ChatMessage[]>([])
  const selectedId = ref<string | null>(null)
  const sendingId = ref<string | null>(null)
  const isSending = ref(false)
  const isLoading = ref(true)
  const isMutating = ref(false)
  const error = ref('')
  const retryAction = shallowRef<RetryAction | null>(null)
  let readRequest: AbortController | null = null
  let chatRequest: AbortController | null = null
  let chatTask: Promise<void> | null = null
  let disposed = false
  let listVersion = 0

  const title = computed(() => conversations.value.find((item) => item.id === selectedId.value)?.title ?? 'Chat')
  const composerBusy = computed(() => isLoading.value || isSending.value || isMutating.value)
  const waitingForReply = computed(() => isSending.value && sendingId.value === selectedId.value)

  function remember(id: string | null) {
    selectedId.value = id
    try {
      if (id) localStorage.setItem(selectionKey, id)
      else localStorage.removeItem(selectionKey)
    } catch { /* History still works when browser storage is disabled. */ }
  }

  function showError(cause: unknown, retry: RetryAction) {
    if (disposed) return
    error.value = cause instanceof Error ? cause.message : 'Something went wrong. Please try again.'
    retryAction.value = retry
  }

  function clearError() {
    error.value = ''
    retryAction.value = null
  }

  async function refreshList(signal?: AbortSignal) {
    const version = ++listVersion
    const items = await api.listConversations(signal)
    if (!disposed && version === listVersion) conversations.value = items
  }

  async function selectConversation(id: string | null, clear = true) {
    if (disposed) return
    if (clear && chatRequest) {
      if (id === selectedId.value) return
      await stopGeneration('navigation')
      if (disposed) return
    }
    readRequest?.abort()
    const controller = new AbortController()
    readRequest = controller
    remember(id)
    clearError()
    const thinking = new Map(clear ? [] : messages.value.map((item) => [item.id, item.thinking]))
    if (clear) messages.value = []
    isLoading.value = Boolean(id)
    if (!id) return
    try {
      const history = await api.getMessages(id, controller.signal)
      if (readRequest === controller && !disposed) {
        messages.value = history.map((item) => thinking.get(item.id)
          ? { ...item, thinking: thinking.get(item.id) } : item)
      }
    } catch (cause) {
      if (controller.signal.aborted || disposed) return
      if (cause instanceof ApiError && cause.status === 404) {
        conversations.value = conversations.value.filter((item) => item.id !== id)
        remember(null)
        messages.value = []
      }
      showError(cause, reload)
    } finally {
      if (readRequest === controller && !disposed) isLoading.value = false
    }
  }

  async function reload() {
    clearError()
    isLoading.value = true
    let loadingMessages = false
    try {
      await refreshList()
      if (disposed) return
      const id = conversations.value.some((item) => item.id === selectedId.value)
        ? selectedId.value : conversations.value[0]?.id ?? null
      loadingMessages = true
      await selectConversation(id)
    } catch (cause) {
      showError(cause, reload)
    } finally {
      if (!disposed && !loadingMessages) isLoading.value = false
    }
  }

  async function newConversation() {
    if (isMutating.value || isLoading.value) return
    if (chatRequest) await stopGeneration('navigation')
    if (disposed || isMutating.value) return
    clearError()
    isMutating.value = true
    try {
      const conversation = await api.createConversation()
      if (disposed) return
      conversations.value.unshift(conversation)
      await selectConversation(conversation.id)
    } catch (cause) {
      showError(cause, newConversation)
    } finally {
      if (!disposed) isMutating.value = false
    }
  }

  async function removeConversation(id: string) {
    if (isMutating.value || sendingId.value === id) return
    clearError()
    isMutating.value = true
    try {
      await api.deleteConversation(id)
      if (disposed) return
      conversations.value = conversations.value.filter((item) => item.id !== id)
      if (selectedId.value === id) await selectConversation(conversations.value[0]?.id ?? null)
    } catch (cause) {
      showError(cause, () => removeConversation(id))
    } finally {
      if (!disposed) isMutating.value = false
    }
  }

  async function renameConversation(id: string, title: string): Promise<void> {
    if (isMutating.value) throw new Error('Please wait for the current change to finish.')
    clearError()
    isMutating.value = true
    try {
      const renamed = await api.renameConversation(id, title.trim())
      if (disposed) return
      // Older list responses must not overwrite the title just saved.
      listVersion += 1
      conversations.value = conversations.value.map((item) => item.id === id ? renamed : item)
    } finally {
      if (!disposed) isMutating.value = false
    }
  }

  async function stopGeneration(reason: 'stopped' | 'navigation' = 'stopped') {
    if (chatRequest) readRequest?.abort()
    chatRequest?.abort(reason)
    await chatTask
  }

  function sendMessage(content: string, documentIds: string[] | null = null, model?: string): Promise<void> {
    const prompt = content.trim()
    if (!prompt || composerBusy.value) return Promise.resolve()
    clearError()
    isSending.value = true
    const controller = new AbortController()
    chatRequest = controller
    chatTask = performSend(prompt, controller, documentIds === null ? null : [...documentIds], model)
    return chatTask
  }

  async function performSend(prompt: string, controller: AbortController, documentIds: string[] | null, model?: string) {
    const previousMessages = new Set(messages.value.map((item) => item.id))
    let id = selectedId.value
    let userId: string | null = null
    let assistant: ChatMessage | null = null
    let saved = false
    try {
      if (!id) {
        isMutating.value = true
        let conversation: Conversation
        try {
          conversation = await api.createConversation(controller.signal)
        } finally {
          if (!disposed) isMutating.value = false
        }
        if (disposed || controller.signal.aborted) return
        conversations.value.unshift(conversation)
        id = conversation.id
        remember(id)
      }
      sendingId.value = id
      userId = crypto.randomUUID()
      assistant = reactive<ChatMessage>({
        id: crypto.randomUUID(), conversation_id: id, role: 'assistant', content: '',
        thinking: '', status: 'streaming', created_at: new Date().toISOString(),
      })
      const pending = assistant
      messages.value.push(
        { id: userId, conversation_id: id, role: 'user', content: prompt, created_at: new Date().toISOString() },
        pending,
      )
      const done = await streamReply(id, prompt, controller.signal, (event) => {
        if (disposed || controller.signal.aborted) return
        if (event.type === 'sources') pending.sources = event.sources
        else if (event.type === 'thinking') pending.thinking += event.text
        else pending.content += event.text
      }, documentIds, model)
      saved = true
      if (disposed) return
      pending.id = done.assistant_message_id
      pending.status = 'complete'
      await refreshList(controller.signal)
      if (selectedId.value === id) await selectConversation(id, false)
    } catch (cause) {
      if (disposed) return
      if (saved) {
        if (!controller.signal.aborted) showError(new Error('Reply saved. Could not refresh history.'), reload)
      } else {
        const cancelled = controller.signal.aborted
        const partial = Boolean(assistant?.content || assistant?.thinking)
        if (assistant && (partial || (cancelled && controller.signal.reason === 'stopped'))) {
          assistant.status = cancelled ? 'cancelled' : 'error'
        } else {
          const assistantId = assistant?.id
          messages.value = messages.value.filter((item) => item.id !== userId && item.id !== assistantId)
        }
        if (!cancelled) {
          const target = id
          showError(cause, async (scope, selectedModel) => {
            if (target) {
              await selectConversation(target)
              if (selectedId.value !== target || error.value) return
              const last = messages.value.at(-1)
              const user = messages.value.at(-2)
              // A lost done event can follow a successful commit. Do not resend it.
              if (last?.role === 'assistant' && !previousMessages.has(last.id)
                && user?.role === 'user' && user.content === prompt) return
            }
            await sendMessage(prompt, scope === undefined ? documentIds : scope, selectedModel ?? model)
          })
        }
      }
    } finally {
      if (chatRequest === controller) {
        chatRequest = null
        chatTask = null
        if (!disposed) {
          isSending.value = false
          sendingId.value = null
        }
      }
    }
  }

  function cancelOnPageHide() {
    chatRequest?.abort('navigation')
  }

  async function retry(documentIds?: string[] | null, model?: string) {
    if (composerBusy.value || !retryAction.value) return
    const action = retryAction.value
    clearError()
    await action(documentIds, model)
  }

  onMounted(async () => {
    window.addEventListener('pagehide', cancelOnPageHide)
    try {
      const saved = localStorage.getItem(selectionKey)
      if (saved) selectedId.value = saved
    } catch { /* Fall back to the most recently updated conversation. */ }
    await reload()
  })

  onBeforeUnmount(() => {
    disposed = true
    readRequest?.abort()
    chatRequest?.abort('navigation')
    window.removeEventListener('pagehide', cancelOnPageHide)
  })

  return {
    conversations, messages, selectedId, sendingId, isSending, isLoading, isMutating,
    error, title, composerBusy, waitingForReply, selectConversation,
    newConversation, removeConversation, renameConversation, sendMessage, stopGeneration, retry,
  }
}
