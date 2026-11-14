<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ChatModel } from '../types/model'

const props = defineProps<{
  models: ChatModel[]
  selectedModel: string
  loading: boolean
  error: string
  disabled: boolean
}>()
const emit = defineEmits<{ 'update:selectedModel': [name: string]; refresh: [] }>()
const unavailable = computed(() => props.selectedModel && !props.models.some((model) => model.name === props.selectedModel))
const refreshed = ref(false)
watch(() => props.loading, (loading, wasLoading) => {
  refreshed.value = !loading && wasLoading && !props.error
})
</script>

<template>
  <div class="model-picker" :aria-busy="loading">
    <div class="model-picker-controls">
      <label for="chat-model">Model</label>
      <select id="chat-model" :value="selectedModel" :disabled="disabled || loading || !models.length || Boolean(error)" aria-describedby="model-status" @change="emit('update:selectedModel', ($event.target as HTMLSelectElement).value)">
        <option v-if="!selectedModel" disabled value="">{{ loading ? 'Loading models…' : 'No chat models' }}</option>
        <option v-if="unavailable" :value="selectedModel" disabled>{{ selectedModel }} · Unavailable</option>
        <option v-for="model in models" :key="model.name" :value="model.name">{{ model.name }} · {{ model.loaded ? 'Loaded' : 'Not loaded' }}</option>
      </select>
      <button class="model-refresh" type="button" :disabled="disabled || loading" @click="emit('refresh')">{{ loading ? 'Refreshing…' : 'Refresh models' }}</button>
    </div>
    <p id="model-status" class="model-status" :class="{ 'model-status--error': error || unavailable }" role="status">
      <template v-if="error">{{ error }}</template>
      <template v-else-if="loading">Checking local models…</template>
      <template v-else-if="unavailable">Choose an available model. Your saved model is no longer installed.</template>
      <template v-else-if="!models.length">No installed chat models. Install a chat model in Ollama, then refresh.</template>
      <template v-else-if="refreshed">Models refreshed. Unloaded models load when you send a message.</template>
      <template v-else>Unloaded models load when you send a message.</template>
    </p>
  </div>
</template>
