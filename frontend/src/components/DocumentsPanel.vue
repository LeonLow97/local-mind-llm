<script setup lang="ts">
import { ref } from 'vue'
import { useDocuments } from '../composables/useDocuments'
import AppIcon from './AppIcon.vue'
import type { DocumentStatus } from '../types/document'

const { documents, isLoading, isUploading, uploadProgress, deletingIds, error, upload, remove, retry } = useDocuments()
const selectedFile = ref<File | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)
const statusLabels: Record<DocumentStatus, string> = {
  pending: 'Pending', processing: 'Processing', completed: 'Ready', failed: 'Failed',
}

function selectFile(event: Event) {
  selectedFile.value = (event.target as HTMLInputElement).files?.[0] ?? null
}

async function submit() {
  if (!selectedFile.value) return
  if (await upload(selectedFile.value)) {
    selectedFile.value = null
    if (fileInput.value) fileInput.value.value = ''
  }
}

function dateLabel(value: string): string {
  return new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}
</script>

<template>
  <section class="documents-panel" aria-labelledby="documents-title">
    <div class="documents-heading">
      <div>
        <h2 id="documents-title">Your documents</h2>
        <p>PDF, TXT, or Markdown. Stored locally.</p>
      </div>
      <button class="documents-button" type="button" :disabled="isLoading" @click="retry">Refresh</button>
    </div>

    <form class="document-upload" aria-label="Upload document" :aria-busy="isUploading" @submit.prevent="submit">
      <label for="document-file">Choose a document</label>
      <div class="document-upload-controls">
        <input id="document-file" ref="fileInput" type="file" accept=".pdf,.txt,.md,.markdown" :disabled="isUploading" @change="selectFile">
        <button class="documents-button documents-button--primary" type="submit" :disabled="!selectedFile || isUploading">{{ isUploading ? 'Uploading…' : 'Upload' }}</button>
      </div>
      <div v-if="isUploading" class="document-progress" role="status">
        <label for="upload-progress">{{ uploadProgress === 100 ? 'Saving upload…' : `Uploading ${uploadProgress}%` }}</label>
        <progress id="upload-progress" :value="uploadProgress" max="100">{{ uploadProgress }}%</progress>
      </div>
    </form>

    <div v-if="error" class="chat-error document-error">
      <p role="alert">{{ error }}</p>
      <button class="documents-button" type="button" @click="retry">Refresh</button>
    </div>
    <p v-if="isLoading" class="documents-note" role="status">Loading documents…</p>
    <p v-else-if="!documents.length" class="documents-note">No documents yet.</p>
    <ul v-else class="document-list" aria-label="Uploaded documents">
      <li v-for="document in documents" :key="document.id" class="document-card">
        <div class="document-info">
          <h3 :title="document.filename">{{ document.filename }}</h3>
          <time :datetime="document.created_at">{{ dateLabel(document.created_at) }}</time>
          <p v-if="document.error" class="document-failure">{{ document.error }}</p>
          <p v-else-if="document.status === 'completed'" class="documents-note">{{ document.chunk_count }} {{ document.chunk_count === 1 ? 'chunk' : 'chunks' }} indexed</p>
        </div>
        <span class="document-status" :class="`document-status--${document.status}`" aria-live="polite">
          <span v-if="document.status === 'processing'" class="stream-indicator" aria-hidden="true"></span>
          {{ statusLabels[document.status] }}
        </span>
        <button class="icon-button document-delete" type="button" :disabled="deletingIds.has(document.id)" :aria-label="`Delete document ${document.filename}`" :title="deletingIds.has(document.id) ? 'Deleting…' : 'Delete document'" @click="remove(document.id)">
          <AppIcon :name="deletingIds.has(document.id) ? 'stop' : 'trash'" />
        </button>
      </li>
    </ul>
    <p class="documents-footnote">Documents are indexed for search. Chat doesn’t use them yet.</p>
  </section>
</template>
