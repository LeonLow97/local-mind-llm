<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import type { ChatMessage as Message } from '../types/chat'
import ChatMessage from './ChatMessage.vue'

const props = defineProps<{ messages: Message[]; loading: boolean }>()
const history = ref<HTMLElement | null>(null)

function scrollToLatest() {
  if (history.value) history.value.scrollTop = history.value.scrollHeight
}

onMounted(scrollToLatest)
// Run after Vue renders the new message so its full height is included.
watch(() => [props.messages.length, props.loading, props.messages.at(-1)?.content, props.messages.at(-1)?.thinking], scrollToLatest, { flush: 'post' })
</script>

<template>
  <section ref="history" class="chat-history" aria-label="Conversation history" tabindex="0">
    <div class="message-list" role="log" aria-label="Messages" aria-live="polite" aria-relevant="additions text" :aria-busy="loading">
      <ChatMessage v-for="message in messages" :key="message.id" :message="message" />
    </div>
    <p v-if="loading" class="pending-message" role="status"><span class="stream-indicator" aria-hidden="true"></span>{{ messages.at(-1)?.content ? 'Writing…' : 'Thinking…' }}</p>
  </section>
</template>
