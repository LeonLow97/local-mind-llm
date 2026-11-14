<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { listDocuments } from '../api/documents'
import type { DocumentRecord } from '../types/document'
import AppIcon from './AppIcon.vue'

const selectedIds = defineModel<string[] | null>({ required: true })
const props = defineProps<{ disabled: boolean }>()
const mode = ref<'all' | 'selected' | 'none'>(selectedIds.value === null ? 'all' : selectedIds.value.length ? 'selected' : 'none')
const documents = ref<DocumentRecord[]>([])
const error = ref('')
const loading = ref(false)
const selectionNotice = ref('')
let request: AbortController | null = null
const label = computed(() => {
  if (mode.value === 'all') return 'All ready documents'
  if (mode.value === 'none') return 'No documents'
  const count = selectedIds.value?.length ?? 0
  return `${count} ${count === 1 ? 'document' : 'documents'} selected`
})

async function load() {
  request?.abort()
  const controller = new AbortController()
  request = controller
  loading.value = true
  error.value = ''
  try {
    const records = await listDocuments(controller.signal)
    if (!controller.signal.aborted) {
      documents.value = records.filter((item) => item.status === 'completed')
      if (selectedIds.value !== null && !props.disabled) {
        const ready = new Set(documents.value.map((item) => item.id))
        const available = selectedIds.value.filter((id) => ready.has(id))
        if (available.length !== selectedIds.value.length) {
          selectedIds.value = available
          selectionNotice.value = 'Unavailable documents were removed from your selection.'
        }
      }
    }
  } catch (cause) {
    if (!controller.signal.aborted) error.value = cause instanceof Error ? cause.message : 'Could not load documents.'
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}

function changeMode(value: 'all' | 'selected' | 'none') {
  if (props.disabled) return
  mode.value = value
  selectionNotice.value = ''
  selectedIds.value = value === 'all' ? null : []
}

function toggleDocument(id: string, checked: boolean) {
  if (props.disabled) return
  const ids = selectedIds.value ?? []
  selectedIds.value = checked ? [...new Set([...ids, id])] : ids.filter((value) => value !== id)
}

function onToggle(event: Event) {
  if ((event.target as HTMLDetailsElement).open) void load()
}

onBeforeUnmount(() => request?.abort())
</script>

<template>
  <details class="document-scope" @toggle="onToggle">
    <summary><AppIcon name="book" /><span>{{ label }}</span><span aria-hidden="true">⌄</span></summary>
    <div class="document-scope-options">
      <fieldset :disabled="disabled">
        <legend>Use documents in this reply</legend>
        <label><input type="radio" name="document-scope" :checked="mode === 'all'" @change="changeMode('all')">All ready documents</label>
        <label><input type="radio" name="document-scope" :checked="mode === 'selected'" @change="changeMode('selected')">Choose documents</label>
        <label><input type="radio" name="document-scope" :checked="mode === 'none'" @change="changeMode('none')">No documents</label>
        <div v-if="mode === 'selected'" class="document-scope-files">
          <p v-if="selectionNotice" role="status">{{ selectionNotice }}</p>
          <p v-if="loading" role="status">Loading documents…</p>
          <div v-else-if="error" class="document-scope-error"><p role="alert">{{ error }}</p><button type="button" @click="load">Retry</button></div>
          <p v-else-if="!documents.length">No ready documents.</p>
          <label v-for="document in documents" :key="document.id">
            <input type="checkbox" :checked="selectedIds?.includes(document.id)" @change="toggleDocument(document.id, ($event.target as HTMLInputElement).checked)">
            <span>{{ document.filename }}</span>
          </label>
        </div>
      </fieldset>
    </div>
  </details>
</template>
