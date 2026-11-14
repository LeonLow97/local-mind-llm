export interface ChatModel {
  name: string
  installed: boolean
  loaded: boolean
}

export interface ModelCatalog {
  models: ChatModel[]
  default_model: string
}
