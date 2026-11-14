<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { ChatMessage as Message } from '../types/chat'
import ChatMessage from './ChatMessage.vue'

const props = defineProps<{ messages: Message[]; loading: boolean; loadingLabel?: string }>()
const history = ref<HTMLElement | null>(null)
const messageList = ref<HTMLElement | null>(null)
let resizeObserver: ResizeObserver | undefined
let followLatest = true

function onScroll() {
  const element = history.value
  if (element) followLatest = element.scrollHeight - element.scrollTop - element.clientHeight < 80
}

function scrollToLatest() {
  if (history.value && followLatest) history.value.scrollTop = history.value.scrollHeight
}

onMounted(() => {
  scrollToLatest()
  if (typeof ResizeObserver !== 'undefined' && messageList.value) {
    resizeObserver = new ResizeObserver(scrollToLatest)
    resizeObserver.observe(messageList.value)
  }
})
onBeforeUnmount(() => resizeObserver?.disconnect())
watch(() => props.messages.length, () => { followLatest = true }, { flush: 'pre' })
// Run after Vue renders the new message so its full height is included.
watch(() => [props.messages.length, props.loading, props.messages.at(-1)?.sources?.length], scrollToLatest, { flush: 'post' })
</script>

<template>
  <section ref="history" class="chat-history" aria-label="Conversation history" tabindex="0" @scroll="onScroll">
    <div ref="messageList" class="message-list" role="log" aria-label="Messages" aria-live="polite" aria-relevant="additions text" :aria-busy="loading">
      <ChatMessage v-for="message in messages" :key="message.id" :message="message" />
    </div>
    <p v-if="loading" class="pending-message" role="status"><span class="stream-indicator" aria-hidden="true"></span>{{ messages.at(-1)?.content ? 'Writing…' : messages.at(-1)?.thinking ? 'Thinking…' : loadingLabel || 'Thinking…' }}</p>
  </section>
</template>
