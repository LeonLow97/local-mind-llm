<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'

const COMPOSITION_CONFIRM_WINDOW_MS = 50

const emit = defineEmits<{ send: [content: string]; stop: [] }>()
const props = withDefaults(defineProps<{ loading: boolean; generating?: boolean }>(), { generating: false })
const draft = ref('')
const textarea = ref<HTMLTextAreaElement | null>(null)
const canSend = computed(() => !props.loading && draft.value.trim().length > 0)
let compositionActive = false
let lastCompositionEndAt: number | null = null

function resize() {
  if (!textarea.value) return
  textarea.value.style.height = 'auto'
  textarea.value.style.height = `${Math.min(textarea.value.scrollHeight, 200)}px`
}

function focus() {
  textarea.value?.focus()
}

function setDraft(content: string) {
  draft.value = content
  focus()
}

function reset() {
  draft.value = ''
  focus()
}

function submit() {
  const content = draft.value.trim()
  if (!content || props.loading) return
  emit('send', content)
  draft.value = ''
  focus()
}

function onCompositionStart() {
  compositionActive = true
  lastCompositionEndAt = null
}

function onCompositionEnd(event: CompositionEvent) {
  compositionActive = false
  lastCompositionEndAt = event.timeStamp
}

function onKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey) return
  // Safari may deliver compositionend before the Enter that confirmed the text.
  const confirmsComposition = lastCompositionEndAt !== null
    && Math.abs(event.timeStamp - lastCompositionEndAt) < COMPOSITION_CONFIRM_WINDOW_MS
  if (event.isComposing || compositionActive || confirmsComposition) return
  event.preventDefault()
  submit()
}

watch(draft, () => nextTick(resize))
defineExpose({ setDraft, reset })
</script>

<template>
  <div class="composer-wrap">
    <form class="composer" aria-label="Send a message" @submit.prevent="submit">
      <label for="prompt" class="sr-only">Your message</label>
      <textarea
        id="prompt"
        ref="textarea"
        v-model="draft"
        name="prompt"
        rows="2"
        placeholder="Message Local"
        aria-describedby="composer-help"
        @compositionstart="onCompositionStart"
        @compositionend="onCompositionEnd"
        @keydown="onKeydown"
      ></textarea>
      <div class="composer-bottom">
        <button v-if="generating" class="send-button stop-generation" type="button" aria-label="Stop generation" title="Stop generation" @click="$emit('stop')"><AppIcon name="stop" /></button>
        <button v-else class="send-button" type="submit" :disabled="!canSend" :aria-label="loading ? 'Waiting for reply' : 'Send message'" :title="loading ? 'Waiting for reply' : 'Send message'">
          <AppIcon name="arrow-up" />
        </button>
      </div>
    </form>
    <p id="composer-help" class="composer-help"><kbd>Enter</kbd> to send <span class="help-divider">·</span> <kbd>Shift + Enter</kbd> for newline</p>
  </div>
</template>
