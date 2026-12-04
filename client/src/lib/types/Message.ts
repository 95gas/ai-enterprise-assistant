import { Source } from "./Chat"

export enum MessageRole {
  User = "user",
  Assistant = "assistant"
}

export type UserMessage = {
  role: MessageRole.User
  content: string
  timestamp?: string
  llm_model: string,
  provider: string,
  attachments?: UserMessageAttachment[]
}

export type UserMessageAttachment = {
  filename: string
  summary?: string
}

/**
 * Phase 45.D — `metadata.actions` carries the per-turn
 * `agent-action` frame snapshot the runtime stamped on the
 * persisted assistant message. React's `PersistentTraceBlock`
 * renders these as a collapsible chip history on every past
 * assistant message; the live in-flight chip-row above the
 * streaming bubble is separate and clears on envelope arrival.
 *
 * Per-frame shape mirrors the live-wire `AgentActionFrame`
 * minus the `type: "agent-action"` discriminator (implicit
 * because the whole array is agent-action frames). Phase 45.C
 * telemetry fields (`tokens_in`, `tokens_out`, `duration_ms`)
 * are always present with `null` when unknown.
 */
export type PersistedAgentActionFrame = {
  // Phase 48.A — `awaiting_approval` joins the persisted phase set
  // so the forensic-replay surface records that an HITL pause
  // happened. The matching resolution frame (complete / error)
  // shares the same correlation id and lands later in the list.
  phase: "summary" | "start" | "complete" | "error" | "awaiting_approval"
  id: string
  tool_name: string
  label: string
  message: string
  detail: string | null
  language: "en" | "it" | "zh"
  ts: string
  tokens_in: number | null
  tokens_out: number | null
  duration_ms: number | null
  meta: Record<string, unknown>
}

export type AssistantMessage = {
  role: MessageRole.Assistant
  content: string
  timestamp?: string
  sources?: Source[]
  metadata: {
    input_tokens: number
    output_tokens: number
    llm_model: string
    chat_name?: string
    /** Phase 45.D — per-turn `agent-action` frame snapshot
     *  rehydrated for the collapsible persistent-trace block. */
    actions?: PersistedAgentActionFrame[]
    hide_citations?: boolean
  }
}

export type SystemMessage = {
  role: "system"
}

export type Message = UserMessage | AssistantMessage

export function createStoppedAssistantMessage(): AssistantMessage {
  return {
    role: MessageRole.Assistant,
    content: "Stopped by the user.",
    timestamp: new Date().toISOString(),
    sources: [],
    metadata: {
      input_tokens: 0,
      output_tokens: 0,
      llm_model: "None",
    },
  }
}
