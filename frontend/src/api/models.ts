import { isRecord, requestJson } from './client'
import type { ChatModel, ModelCatalog } from '../types/model'

function isChatModel(value: unknown): value is ChatModel {
  return isRecord(value) && typeof value.name === 'string' && value.name.trim().length > 0
    && typeof value.installed === 'boolean' && typeof value.loaded === 'boolean'
}

export async function listModels(signal?: AbortSignal): Promise<ModelCatalog> {
  const data = await requestJson('/models', { signal })
  if (!isRecord(data) || !Array.isArray(data.models) || !data.models.every(isChatModel)
    || typeof data.default_model !== 'string' || !data.default_model.trim()) {
    throw new Error('The server returned an invalid model list.')
  }
  return { models: data.models, default_model: data.default_model }
}
