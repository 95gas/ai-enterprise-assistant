export type ModelUsage = {
  model: string
  provider: string
  limit_reset_period: string
  resetting_datetime: string
  tokens_limit: number
  tot_tokens: number
  tot_tokens_timeframe: number
  context_window: number
}

export type SelectableChatModel = {
  id: string
  name: string
  description?: string
  context_window?: number
}

export type ChatModelStatus = {
  chat_model: ModelUsage
  total_tokens_timeframe: number
  models: ModelUsage[]
  available_models?: SelectableChatModel[]
}
