<script setup lang="ts">
import { ref } from 'vue'
import { useDocuments } from '../composables/useDocuments'
import AppIcon from './AppIcon.vue'
import type { DocumentStatus } from '../types/document'

const {
  documents, isLoading, isUploading, uploadProgress, deletingIds, error,
  isRefreshing, refreshMessage, uploadDocument, deleteDocument, refreshDocuments,
} = useDocuments()
const selectedFile = ref<File | null>(null)
const isDragging = ref(false)
const uploadNotice = ref('')
const statusLabels: Record<DocumentStatus, string> = {
  pending: 'Pending', processing: 'Processing', completed: 'Ready', failed: 'Failed',
}

function setFile(file: File | undefined) {
  if (!file || isUploading.value) return
  selectedFile.value = file
  uploadNotice.value = ''
}

function selectFile(event: Event) {
  const input = event.currentTarget as HTMLInputElement
  setFile(input.files?.[0])
  input.value = ''
}

function dropFile(event: DragEvent) {
  isDragging.value = false
  setFile(event.dataTransfer?.files?.[0])
}

async function submit() {
  if (!selectedFile.value) return
  uploadNotice.value = ''
  if (await uploadDocument(selectedFile.value)) {
    selectedFile.value = null
    uploadNotice.value = 'Upload received. Processing has started.'
  }
}

function fileSizeLabel(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function dateLabel(value: string): string {
  return new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}
</script>

<template>
  <section class="documents-panel" aria-labelledby="documents-title">
    <header class="documents-heading">
      <div>
        <p class="documents-eyebrow">DOCUMENT LIBRARY</p>
        <h2 id="documents-title">Add documents to your chat</h2>
        <p>Upload a file, wait until it is ready, then ask questions about it.</p>
      </div>
      <div class="documents-heading-actions">
        <p v-if="refreshMessage" class="refresh-feedback" role="status" aria-live="polite">
          <span v-if="!isRefreshing" class="refresh-check" aria-hidden="true"><AppIcon name="check" /></span>
          {{ refreshMessage }}
        </p>
        <button class="documents-button refresh-button" type="button" :disabled="isLoading || isRefreshing" :aria-busy="isRefreshing" @click="refreshDocuments">
          {{ isRefreshing ? 'Refreshing…' : 'Refresh list' }}
        </button>
      </div>
    </header>

    <form class="document-upload" aria-label="Upload document" :aria-busy="isUploading" @submit.prevent="submit">
      <div class="upload-intro">
        <span class="upload-symbol"><AppIcon name="book" /></span>
        <div>
          <h3>Upload a document</h3>
          <p>PDF, TXT, or Markdown files. Your files stay on this machine.</p>
        </div>
      </div>

      <label
        class="document-dropzone"
        :class="{ 'document-dropzone--active': isDragging, 'document-dropzone--selected': selectedFile }"
        for="document-file"
        @dragover.prevent="isDragging = true"
        @dragleave.prevent="isDragging = false"
        @drop.prevent="dropFile"
      >
        <input id="document-file" class="sr-only" type="file" accept=".pdf,.txt,.md,.markdown" :disabled="isUploading" @change="selectFile">
        <span class="dropzone-copy">
          <strong>{{ isDragging ? 'Drop your file here' : selectedFile ? selectedFile.name : 'Choose a file or drag it here' }}</strong>
          <span>{{ selectedFile ? fileSizeLabel(selectedFile.size) : 'PDF, TXT, or Markdown files' }}</span>
        </span>
        <span class="browse-files">Browse files</span>
      </label>

      <div v-if="isUploading" class="document-progress" role="status" aria-live="polite">
        <div class="progress-label">
          <span>{{ uploadProgress === 100 ? 'Saving upload…' : `Uploading ${uploadProgress}%` }}</span>
        </div>
        <progress id="upload-progress" :value="uploadProgress" max="100" aria-label="Upload progress">{{ uploadProgress }}%</progress>
      </div>

      <p v-if="uploadNotice" class="upload-success" role="status">{{ uploadNotice }} You can keep chatting while it processes.</p>

      <div class="upload-actions">
        <p class="upload-hint">{{ selectedFile ? 'Your file is ready to upload.' : 'Select a file above to enable upload.' }}</p>
        <button class="documents-button documents-button--primary upload-submit" type="submit" :disabled="!selectedFile || isUploading">
          {{ isUploading ? 'Uploading…' : 'Upload document' }}
        </button>
      </div>
    </form>

    <ol class="document-steps" aria-label="How to use your documents">
      <li><span>1</span><p>Upload a file</p></li>
      <li><span>2</span><p>Wait for <strong>Ready</strong></p></li>
      <li><span>3</span><p>Ask about it in chat</p></li>
    </ol>

    <div v-if="error" class="chat-error document-error">
      <p role="alert">{{ error }}</p>
      <button class="documents-button" type="button" :disabled="isRefreshing" @click="refreshDocuments">{{ isRefreshing ? 'Refreshing…' : 'Try again' }}</button>
    </div>

    <section class="uploaded-documents" aria-labelledby="uploaded-documents-title">
      <div class="uploaded-heading">
        <div>
          <h3 id="uploaded-documents-title">Your uploaded files</h3>
          <p>Ready files can be included in chat from the document selector.</p>
        </div>
        <span v-if="!isLoading" class="document-count">{{ documents.length }} {{ documents.length === 1 ? 'file' : 'files' }}</span>
      </div>

      <p v-if="isLoading" class="documents-empty" role="status">Loading your documents…</p>
      <div v-else-if="!documents.length" class="documents-empty">
        <span class="empty-document-icon"><AppIcon name="book" /></span>
        <p>No documents yet</p>
        <span>Upload your first file above to use it in a chat.</span>
      </div>
      <ul v-else class="document-list" aria-label="Uploaded documents">
        <li v-for="document in documents" :key="document.id" class="document-card">
          <div class="document-file-icon"><AppIcon name="book" /></div>
          <div class="document-info">
            <h4 :title="document.filename">{{ document.filename }}</h4>
            <time :datetime="document.created_at">Added {{ dateLabel(document.created_at) }}</time>
            <p v-if="document.error" class="document-failure">{{ document.error }}</p>
            <p v-else-if="document.status === 'completed'" class="documents-note">{{ document.chunk_count }} {{ document.chunk_count === 1 ? 'chunk' : 'chunks' }} indexed</p>
          </div>
          <span class="document-status" :class="`document-status--${document.status}`" :aria-label="`Status: ${statusLabels[document.status]}`" aria-live="polite">
            <span class="document-status-dot" :class="{ 'document-status-dot--busy': document.status === 'processing' }" aria-hidden="true"></span>
            {{ statusLabels[document.status] }}
          </span>
          <button class="icon-button document-delete" type="button" :disabled="deletingIds.has(document.id)" :aria-label="`Delete document ${document.filename}`" :title="deletingIds.has(document.id) ? 'Deleting…' : 'Delete document'" @click="deleteDocument(document.id)">
            <AppIcon :name="deletingIds.has(document.id) ? 'stop' : 'trash'" />
          </button>
        </li>
      </ul>
    </section>
  </section>
</template>
