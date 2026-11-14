<script setup lang="ts">
import { computed } from 'vue'
import { renderMarkdown } from '../markdown'
import type { ChatMessage } from '../types/chat'

const props = defineProps<{ message: ChatMessage }>()
const formattedContent = computed(() => (
  props.message.role === 'assistant' ? renderMarkdown(props.message.content) : ''
))
const isThinking = computed(() => props.message.status === 'streaming' && !props.message.content)
</script>

<template>
  <article class="message" :class="`message--${message.role}`" :data-generation-status="message.status" :aria-label="message.role === 'user' ? 'Your message' : 'Assistant message'">
    <span class="message-author">{{ message.role === 'user' ? 'You' : 'Local' }}</span>
    <template v-if="message.role === 'assistant'">
      <details v-if="message.thinking" class="thinking-section" :open="isThinking">
        <summary>{{ isThinking ? 'Thinking…' : 'Thinking' }}</summary>
        <div class="thinking-text">{{ message.thinking }}</div>
      </details>
      <div v-if="message.content" class="message-content markdown-content" v-html="formattedContent" />
      <p v-if="message.status === 'cancelled' || message.status === 'error'" class="response-note" role="status">{{ message.status === 'cancelled' ? 'Stopped · Partial output' : 'Incomplete response' }}</p>
    </template>
    <div v-else class="message-content">{{ message.content }}</div>
  </article>
</template>
