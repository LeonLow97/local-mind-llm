<script setup lang="ts">
import { computed, nextTick, ref, watch, watchEffect } from 'vue'
import AppIcon from './components/AppIcon.vue'
import ChatComposer from './components/ChatComposer.vue'
import ChatHistory from './components/ChatHistory.vue'
import ConversationSidebar from './components/ConversationSidebar.vue'
import DocumentsPanel from './components/DocumentsPanel.vue'
import DocumentScope from './components/DocumentScope.vue'
import ModelSelector from './components/ModelSelector.vue'
import { useConversations } from './composables/useConversations'
import { useModels } from './composables/useModels'

const {
  conversations, messages, selectedId, sendingId, isLoading, isMutating, isSending, error, title,
  composerBusy, waitingForReply, selectConversation, newConversation, removeConversation,
  renameConversation, sendMessage, stopGeneration, retry,
} = useConversations()
const { models, selectedModel, currentModel, loading: modelsLoading, error: modelsError, ready: modelReady, refresh: refreshModels } = useModels()
const modelLoadingLabel = computed(() => currentModel.value?.loaded
  ? 'Preparing response…' : `Loading ${selectedModel.value}… This can take a moment.`)
watch(isSending, (sending, wasSending) => {
  if (wasSending && !sending) void refreshModels()
})
const composer = ref<InstanceType<typeof ChatComposer> | null>(null)
const historyDialog = ref<HTMLDialogElement | null>(null)
const drawerOpen = ref(false)
const isDark = ref(true)
const showingDocuments = ref(false)
const documentScope = ref<string[] | null>(null)

watchEffect(() => {
  document.documentElement.dataset.theme = isDark.value ? 'dark' : 'light'
  document.querySelector('meta[name="theme-color"]')?.setAttribute(
    'content', isDark.value ? '#212121' : '#ffffff',
  )
})

const suggestions = [
  { icon: 'spark', title: 'Explore', prompt: 'Help me explore an idea: ' },
  { icon: 'plan', title: 'Plan', prompt: 'Help me make a step-by-step plan for ' },
  { icon: 'book', title: 'Learn', prompt: 'Explain this concept in simple terms: ' },
] as const

async function openHistory() {
  drawerOpen.value = true
  await nextTick()
  historyDialog.value?.showModal()
}

function closeHistory() {
  historyDialog.value?.close()
  drawerOpen.value = false
}

async function newChat() {
  showingDocuments.value = false
  closeHistory()
  await newConversation()
  composer.value?.reset()
}

async function selectChat(id: string) {
  showingDocuments.value = false
  closeHistory()
  await selectConversation(id)
  composer.value?.reset()
}

async function toggleDocuments() {
  if (!showingDocuments.value) await stopGeneration('navigation')
  showingDocuments.value = !showingDocuments.value
}

function sendPrompt(content: string) {
  if (modelReady.value) void sendMessage(content, documentScope.value, selectedModel.value)
}
</script>

<template>
  <a class="skip-link" :href="showingDocuments ? '#document-file' : '#prompt'">{{ showingDocuments ? 'Skip to document upload' : 'Skip to message input' }}</a>
  <div class="workspace">
    <aside class="sidebar" aria-label="Workspace sidebar">
      <ConversationSidebar :conversations="conversations" :selected-id="selectedId" :sending-id="sendingId" :busy="isMutating" :loading="isLoading" :rename-conversation="renameConversation" @create="newChat" @select="selectChat" @remove="removeConversation" />
    </aside>

    <dialog ref="historyDialog" class="history-dialog" aria-label="Conversations" @close="drawerOpen = false" @click="($event.target === $event.currentTarget) && closeHistory()">
      <div class="history-drawer">
        <ConversationSidebar v-if="drawerOpen" :conversations="conversations" :selected-id="selectedId" :sending-id="sendingId" :busy="isMutating" :loading="isLoading" :rename-conversation="renameConversation" closeable @create="newChat" @select="selectChat" @remove="removeConversation" @close="closeHistory" />
      </div>
    </dialog>

    <main id="conversation" class="main-panel">
      <header class="topbar">
        <button class="mobile-history icon-button" type="button" aria-label="Open conversations" aria-haspopup="dialog" :aria-expanded="drawerOpen" @click="openHistory"><AppIcon name="menu" /></button>
        <div class="page-title"><h1 :title="showingDocuments ? 'Documents' : title">{{ showingDocuments ? 'Documents' : title }}</h1></div>
        <div class="topbar-actions">
          <button class="documents-button documents-toggle" type="button" :aria-pressed="showingDocuments" @click="toggleDocuments">{{ showingDocuments ? 'Back to chat' : 'Documents' }}</button>
          <span class="preview-badge"><span class="status-dot"></span> Local model</span>
          <button class="theme-toggle" type="button" role="switch" aria-label="Dark mode" :aria-checked="isDark" :title="isDark ? 'Switch to light mode' : 'Switch to dark mode'" @click="isDark = !isDark">
            <AppIcon :name="isDark ? 'sun' : 'moon'" />
          </button>
          <button class="mobile-new-chat" type="button" :disabled="isMutating || isLoading" aria-label="New conversation" title="New conversation" @click="newChat"><AppIcon name="plus" /></button>
        </div>
      </header>

      <DocumentsPanel v-if="showingDocuments" />
      <div v-show="!showingDocuments" class="chat-area" :class="{ 'chat-area--empty': !messages.length }">
        <p v-if="isLoading && !messages.length" class="history-loading" role="status">Loading conversation…</p>
        <section v-else-if="!messages.length" class="welcome" aria-labelledby="welcome-title">
          <div class="welcome-symbol"><AppIcon name="spark" /></div>
          <h2 id="welcome-title">What’s on your mind?</h2>
          <div class="suggestions" aria-label="Prompt starters">
            <button v-for="suggestion in suggestions" :key="suggestion.title" class="suggestion" type="button" @click="composer?.setDraft(suggestion.prompt)">
              <AppIcon :name="suggestion.icon" /><span>{{ suggestion.title }}</span>
            </button>
          </div>
          <div class="welcome-documents">
            <div class="welcome-documents-copy">
              <strong>Want to ask about your own files?</strong>
              <span>Upload a PDF, text, or Markdown file to get started.</span>
            </div>
            <button class="welcome-documents-button" type="button" @click="toggleDocuments">
              <AppIcon name="book" /><span>Upload documents</span><AppIcon name="arrow-right" />
            </button>
          </div>
        </section>
        <ChatHistory v-else :messages="messages" :loading="waitingForReply" :loading-label="modelLoadingLabel" />

        <div class="chat-bottom">
          <div v-if="error" class="chat-error">
            <p role="alert">{{ error }}</p>
            <button type="button" :disabled="composerBusy" @click="retry(documentScope, selectedModel || undefined)">Retry</button>
          </div>
          <ModelSelector v-model:selected-model="selectedModel" :models="models" :loading="modelsLoading" :error="modelsError" :disabled="isSending" @refresh="refreshModels" />
          <DocumentScope v-model="documentScope" :disabled="composerBusy" />
          <ChatComposer ref="composer" :loading="composerBusy || !modelReady" :generating="isSending" @send="sendPrompt" @stop="stopGeneration()" />
        </div>
      </div>
    </main>
  </div>
</template>
