<script setup lang="ts">
import { nextTick, ref } from 'vue'
import type { Conversation } from '../types/chat'
import AppIcon from './AppIcon.vue'

const props = withDefaults(defineProps<{
  conversations: Conversation[]
  selectedId: string | null
  sendingId: string | null
  busy: boolean
  loading: boolean
  closeable?: boolean
  renameConversation: (id: string, title: string) => Promise<void>
}>(), { closeable: false })

defineEmits<{
  create: []
  select: [id: string]
  remove: [id: string]
  close: []
}>()

const editingId = ref<string | null>(null)
const titleDraft = ref('')
const renameError = ref('')
const navigation = ref<HTMLElement | null>(null)
const renameTriggers = ref<HTMLButtonElement[]>([])

async function startRename(conversation: Conversation) {
  editingId.value = conversation.id
  titleDraft.value = conversation.title
  renameError.value = ''
  await nextTick()
  const input = navigation.value?.querySelector<HTMLInputElement>('.rename-conversation-input')
  input?.focus()
  input?.select()
}

async function cancelRename() {
  const id = editingId.value
  editingId.value = null
  renameError.value = ''
  await nextTick()
  renameTriggers.value.find((button) => button.dataset.conversationId === id)?.focus()
}

async function saveRename() {
  const id = editingId.value
  const title = titleDraft.value.trim()
  if (!id || !title || title.length > 120 || props.busy) return
  renameError.value = ''
  try {
    await props.renameConversation(id, title)
    await cancelRename()
  } catch (cause) {
    renameError.value = cause instanceof Error ? cause.message : 'Could not rename this chat. Please try again.'
    await nextTick()
    navigation.value?.querySelector<HTMLInputElement>('.rename-conversation-input')?.focus()
  }
}
</script>

<template>
  <div class="sidebar-brand-row">
    <a class="brand" href="./" aria-label="Local home">
      <span class="brand-mark" aria-hidden="true">L<span></span></span>
      <span>Local</span>
    </a>
    <button v-if="closeable" class="icon-button" type="button" aria-label="Close conversations" @click="$emit('close')">
      <AppIcon name="close" />
    </button>
  </div>
  <button class="new-chat-button" type="button" :disabled="busy || loading" @click="$emit('create')">
    <AppIcon name="plus" /> New chat
  </button>
  <nav ref="navigation" class="conversation-nav" aria-label="Conversations">
    <p v-if="loading && !conversations.length" class="sidebar-note" role="status">Loading chats…</p>
    <p v-else-if="!conversations.length" class="sidebar-note">No conversations yet</p>
    <div v-for="conversation in conversations" :key="conversation.id" class="conversation-row" :class="{ 'is-active': conversation.id === selectedId }">
      <form v-if="editingId === conversation.id" class="conversation-rename" aria-label="Rename conversation" :aria-busy="busy" @submit.prevent="saveRename" @keydown.esc.stop.prevent="!busy && cancelRename()">
        <input v-model="titleDraft" class="rename-conversation-input" type="text" aria-label="Conversation title" maxlength="120" required :disabled="busy" autocomplete="off" @input="renameError = ''">
        <button class="conversation-action" type="submit" :disabled="busy || !titleDraft.trim()" aria-label="Save conversation title" title="Save"><AppIcon name="check" /></button>
        <button class="conversation-action" type="button" :disabled="busy" aria-label="Cancel rename" title="Cancel" @click="cancelRename"><AppIcon name="close" /></button>
        <p v-if="renameError" class="rename-error" role="alert">{{ renameError }}</p>
      </form>
      <template v-else>
        <button class="conversation-link" type="button" :disabled="busy" :aria-current="conversation.id === selectedId ? 'page' : undefined" :title="conversation.title" @click="$emit('select', conversation.id)">
          <AppIcon name="chat" />
          <span>{{ conversation.title }}</span>
          <span v-if="sendingId === conversation.id" class="active-dot" aria-label="Waiting for reply"></span>
        </button>
        <button ref="renameTriggers" class="conversation-action rename-conversation" type="button" :disabled="busy" :data-conversation-id="conversation.id" :aria-label="`Rename ${conversation.title}`" title="Rename conversation" @click="startRename(conversation)"><AppIcon name="edit" /></button>
        <button class="conversation-action delete-conversation" type="button" :disabled="busy || sendingId === conversation.id" :aria-label="`Delete ${conversation.title}`" title="Delete conversation" @click="$emit('remove', conversation.id)">
          <AppIcon name="trash" />
        </button>
      </template>
    </div>
  </nav>
  <div class="sidebar-footer"><span class="status-dot"></span> Saved conversations</div>
</template>
