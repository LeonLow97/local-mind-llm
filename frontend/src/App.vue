<script setup lang="ts">
import { nextTick, ref, watchEffect } from 'vue'
import AppIcon from './components/AppIcon.vue'
import ChatComposer from './components/ChatComposer.vue'
import ChatHistory from './components/ChatHistory.vue'
import ConversationSidebar from './components/ConversationSidebar.vue'
import { useConversations } from './composables/useConversations'

const {
  conversations, messages, selectedId, sendingId, isLoading, isMutating, isSending, error, title,
  composerBusy, waitingForReply, selectConversation, newConversation, removeConversation,
  renameConversation, sendMessage, stopGeneration, retry,
} = useConversations()
const composer = ref<InstanceType<typeof ChatComposer> | null>(null)
const historyDialog = ref<HTMLDialogElement | null>(null)
const drawerOpen = ref(false)
const isDark = ref(true)

watchEffect(() => {
  document.documentElement.dataset.theme = isDark.value ? 'dark' : 'light'
  document.querySelector('meta[name="theme-color"]')?.setAttribute(
    'content', isDark.value ? '#181c19' : '#fcfcfa',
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
  closeHistory()
  await newConversation()
  composer.value?.reset()
}

async function selectChat(id: string) {
  closeHistory()
  await selectConversation(id)
  composer.value?.reset()
}
</script>

<template>
  <a class="skip-link" href="#prompt">Skip to message input</a>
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
        <div class="page-title"><h1 :title="title">{{ title }}</h1></div>
        <div class="topbar-actions">
          <span class="preview-badge"><span class="status-dot"></span> Local model</span>
          <button class="theme-toggle" type="button" role="switch" aria-label="Dark mode" :aria-checked="isDark" :title="isDark ? 'Switch to light mode' : 'Switch to dark mode'" @click="isDark = !isDark">
            <AppIcon :name="isDark ? 'sun' : 'moon'" />
          </button>
          <button class="mobile-new-chat" type="button" :disabled="isMutating || isLoading" aria-label="New conversation" title="New conversation" @click="newChat"><AppIcon name="plus" /></button>
        </div>
      </header>

      <div class="chat-area" :class="{ 'chat-area--empty': !messages.length }">
        <p v-if="isLoading && !messages.length" class="history-loading" role="status">Loading conversation…</p>
        <section v-else-if="!messages.length" class="welcome" aria-labelledby="welcome-title">
          <div class="welcome-symbol"><AppIcon name="spark" /></div>
          <h2 id="welcome-title">What’s on your mind?</h2>
          <div class="suggestions" aria-label="Prompt starters">
            <button v-for="suggestion in suggestions" :key="suggestion.title" class="suggestion" type="button" @click="composer?.setDraft(suggestion.prompt)">
              <AppIcon :name="suggestion.icon" /><span>{{ suggestion.title }}</span>
            </button>
          </div>
        </section>
        <ChatHistory v-else :messages="messages" :loading="waitingForReply" />

        <div class="chat-bottom">
          <div v-if="error" class="chat-error">
            <p role="alert">{{ error }}</p>
            <button type="button" :disabled="composerBusy" @click="retry">Retry</button>
          </div>
          <ChatComposer ref="composer" :loading="composerBusy" :generating="isSending" @send="sendMessage" @stop="stopGeneration()" />
        </div>
      </div>
    </main>
  </div>
</template>
