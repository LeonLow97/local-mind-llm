<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { renderMarkdown } from '../markdown'
import { useCodeCopy } from '../composables/useCodeCopy'
import type { ChatMessage } from '../types/chat'

const MARKDOWN_RENDER_INTERVAL_MS = 80

const props = defineProps<{ message: ChatMessage }>()
const renderedContent = ref(props.message.content)
let markdownRenderTimer: ReturnType<typeof setTimeout> | undefined
// Batch token updates so long Markdown replies are not reparsed for every token.
watch(() => [props.message.content, props.message.status], () => {
  if (props.message.status !== 'streaming') {
    clearTimeout(markdownRenderTimer)
    markdownRenderTimer = undefined
    renderedContent.value = props.message.content
  } else if (markdownRenderTimer === undefined) {
    markdownRenderTimer = setTimeout(() => {
      renderedContent.value = props.message.content
      markdownRenderTimer = undefined
    }, MARKDOWN_RENDER_INTERVAL_MS)
  }
})
const formattedContent = computed(() => (
  props.message.role === 'assistant' ? renderMarkdown(renderedContent.value) : ''
))
const isThinking = computed(() => props.message.status === 'streaming' && !props.message.content)
const { copyAnnouncement, copyCode } = useCodeCopy()

onBeforeUnmount(() => clearTimeout(markdownRenderTimer))
</script>

<template>
  <article class="message" :class="`message--${message.role}`" :data-generation-status="message.status" :aria-label="message.role === 'user' ? 'Your message' : 'Assistant message'">
    <span class="message-author">{{ message.role === 'user' ? 'You' : 'Local' }}</span>
    <template v-if="message.role === 'assistant'">
      <details v-if="message.thinking" class="thinking-section" :open="isThinking">
        <summary>{{ isThinking ? 'Thinking…' : 'Thinking' }}</summary>
        <div class="thinking-text">{{ message.thinking }}</div>
      </details>
      <div v-if="message.content" class="message-content markdown-content" v-html="formattedContent" @click="copyCode" />
      <details v-if="message.sources?.length" class="message-sources">
        <summary>Sources · {{ message.sources.length }}</summary>
        <ol aria-label="Referenced document passages">
          <li v-for="source in message.sources" :key="source.chunk_id">
            <span class="source-reference">[{{ source.citation }}]</span>
            <span class="source-filename">{{ source.filename }}</span>
            <span class="source-chunk">Chunk {{ source.chunk_index + 1 }}</span>
          </li>
        </ol>
      </details>
      <p v-if="message.status === 'cancelled' || message.status === 'error'" class="response-note" role="status">{{ message.status === 'cancelled' ? 'Stopped · Partial output' : 'Incomplete response' }}</p>
    </template>
    <div v-else class="message-content">{{ message.content }}</div>
    <span class="sr-only" role="status" aria-live="polite">{{ copyAnnouncement }}</span>
  </article>
</template>
