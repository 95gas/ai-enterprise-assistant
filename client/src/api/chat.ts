import { Chat, ChatWithMessages, Invoke } from "@/lib/types/Chat"
import { AssistantMessage, Message, UserMessage } from "@/lib/types/Message"
import RequestError from "@/lib/types/RequestError";

export type ChatApprovalRequest = {
  approvalId: string
  toolName: string
  arguments: Record<string, unknown>
  targetPath?: string
  preview?: unknown
}

export type ChatApprovalChoice = "deny" | "once" | "chat"

type ChatResponsePayload = {
  status?: unknown
  approval_id?: unknown
  tool_name?: unknown
  arguments?: Record<string, unknown>
  target_path?: unknown
  preview?: unknown
  error?: { message?: unknown }
  detail?: unknown
  answer?: unknown
  sources?: Invoke["sources"]
  attachments?: Invoke["attachments"]
  metadata?: Invoke["metadata"]
}

export class ActiveChatTurnError extends Error {
  constructor() {
    super("A chat turn is already active.")
    this.name = "ActiveChatTurnError"
  }
}

function friendlyChatErrorFallback(): string {
  const locale = localStorage.getItem("vite-ui-locale") ?? import.meta.env.VITE_LOCALE
  if (locale === "it") return "Mi dispiace, non sono riuscito a completare la richiesta. Riprova tra poco."
  if (locale === "zh") return "抱歉，我现在无法完成这项请求。请稍后再试。"
  return "Sorry, I couldn't complete that just now. Please try again in a moment."
}

export function isPlaceholderChatName(name: string | null | undefined): boolean {
  const normalizedName = name?.trim().toLowerCase()
  return normalizedName === "new chat"
    || normalizedName === "conversation title generation request"
}

export function getChatNameFromFirstMessage(message: string): string {
  let title = message.split(/\r?\n/, 1)[0]?.replace(/\s+/g, " ").trim() ?? ""
  title = title.split(/(?<=[.!?])\s+/, 1)[0]?.trim() ?? ""
  title = title.split(/\s+/).slice(0, 8).join(" ").replace(/[ ,;:.!?-]+$/, "")
  if (title.length > 64) {
    title = title.slice(0, 64).replace(/\s+\S*$/, "").replace(/[ ,;:-]+$/, "") || title.slice(0, 64)
  }
  return title || "New conversation"
}

async function chatCompletion(
  chatId: string,
  action: "regenerate" | "expand" | "chat",
  userMessage: UserMessage,
  internal_knowledge: boolean,
  checkpoint: number | null,
  assistantAnswer: AssistantMessage | null,
  chatName: string | null,
  socketId: string | undefined,
  workspaceFiles: Record<string, string> = {},
  uploadedFiles: File[] = [],
  signal?: AbortSignal,
  approvalId: string | null = null,
  approvalAttempts = 0,
  useGoogleWorkspace = false,
  onApproval?: (approval: ChatApprovalRequest) => Promise<ChatApprovalChoice>,
  webSearchEnabled = true,
  documentSearchEnabled = true,
  selectedModel?: string,
  localFilesystemEnabled = false,
  localFilesystemPaths: string[] = [],
): Promise<Invoke> {
  const locale = localStorage.getItem('vite-ui-locale') ?? import.meta.env.VITE_LOCALE
  const uploadedFilePayload = await Promise.all(uploadedFiles.map(async (file) => {
    const bytes = new Uint8Array(await file.arrayBuffer())
    let binary = ""
    for (let offset = 0; offset < bytes.length; offset += 0x8000) {
      binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000))
    }
    return {
      filename: file.name,
      media_type: file.type || "application/octet-stream",
      content_base64: btoa(binary),
    }
  }))

  const response = await fetch(`/api/general/v0/chats/${chatId}/invoke` , {
    method: "POST",
    credentials: 'same-origin',
    body: JSON.stringify({
      invoke: action,
      selected_language: locale,
      user_question: userMessage.content,
      internal_knowledge: internal_knowledge,
      checkpoint: checkpoint,
      assistant_answer: assistantAnswer,
      chat_name: chatName,
      socket_id: socketId,
      workspace_files: workspaceFiles,
      uploaded_files: uploadedFilePayload,
      approval_id: approvalId,
      use_google_workspace: useGoogleWorkspace,
      web_search_enabled: webSearchEnabled,
      document_search_enabled: documentSearchEnabled,
      local_filesystem_enabled: localFilesystemEnabled,
      local_filesystem_paths: localFilesystemPaths,
      selected_model: selectedModel,
    }),
    signal,
    headers: {
      'Content-Type': "application/json; charset=UTF-8",
    },
  })

  let valueResponse: ChatResponsePayload
  try {
    valueResponse = await response.json() as ChatResponsePayload
  } catch {
    if (response.status >= 500) {
      return {
        answer: friendlyChatErrorFallback(),
        sources: [],
        metadata: { input_tokens: 0, output_tokens: 0, llm_model: "None" },
      }
    }
    throw new Error(
      "The request could not be completed. Please try again.",
    )
  }

  if (response.status === 202 && valueResponse.status === "approval_required") {
    if (approvalAttempts >= 4) {
      throw new Error("The agent requested too many approvals in one turn.")
    }
    if (typeof valueResponse.approval_id !== "string") {
      throw new Error("The approval response did not include an approval ID.")
    }

    if (typeof onApproval !== "function") {
      throw new Error("An approval is required, but no approval UI is available.")
    }
    const choice = await onApproval({
      approvalId: valueResponse.approval_id,
      toolName: typeof valueResponse.tool_name === "string" ? valueResponse.tool_name : "Workspace action",
      arguments: valueResponse.arguments ?? {},
      targetPath: typeof valueResponse.target_path === "string" ? valueResponse.target_path : undefined,
      preview: valueResponse.preview,
    })
    try {
      const resolution = await resolveApproval(valueResponse.approval_id, choice)
      if (!resolution.resolved) throw new Error("The approval request could not be resolved.")
    } catch (error) {
      throw new Error(`The approval could not be resolved: ${(error as Error).message}`)
    }
    if (choice === "deny") {
      return {
        answer: valueResponse.tool_name === "run_code_agent"
          ? "The Python task was declined, so it was not run."
          : "The requested action was declined and was not carried out.",
        sources: [],
        metadata: { input_tokens: 0, output_tokens: 0, llm_model: "None" },
      }
    }

    return chatCompletion(
      chatId,
      action,
      userMessage,
      internal_knowledge,
      checkpoint,
      assistantAnswer,
      chatName,
      socketId,
      workspaceFiles,
      uploadedFiles,
      signal,
      valueResponse.approval_id,
      approvalAttempts + 1,
      useGoogleWorkspace,
      onApproval,
      webSearchEnabled,
      documentSearchEnabled,
      selectedModel,
      localFilesystemEnabled,
      localFilesystemPaths,
    )
  }
  
  if (!response.ok) {
    if (response.status === 409 && valueResponse?.detail === "A chat turn is already active.") {
      throw new ActiveChatTurnError()
    }
    const errorMessage = response.status >= 500
      ? friendlyChatErrorFallback()
      : (
      valueResponse?.error?.message ||
      valueResponse?.detail ||
      "The request could not be completed. Please try again."
      )
    return {
      answer: typeof errorMessage === "string" ? errorMessage : String(errorMessage),
      sources: [],
      metadata: {
        input_tokens: 0,
        output_tokens: 0,
        llm_model: "None",
      }
    }
  }

  return valueResponse as Invoke
}

async function newChat(chat_name: string | null) {
  // In the API call, create a new DB entry with user, chat_name, chat_id. Leave empty the messages  
  const response = await fetch('/api/general/v0/chats', {
    method: 'POST',
    credentials: 'same-origin',
    body: JSON.stringify({chat_name}),
    headers: {
      'Content-Type': "application/json; charset=UTF-8",      
    },
  })

  return response
}

async function getChats() {
  const maxAttempts = 3

  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    const controller = new AbortController()
    const timeoutId = setTimeout(() => controller.abort(), 15_000)

    try {
      const response = await fetch('/api/general/v0/chats', {
        method: 'GET',
        credentials: 'same-origin',
        headers: {
          'Content-Type': "application/json; charset=UTF-8",
        },
        signal: controller.signal
      })

      if (!response.ok) {
        const error = new RequestError(response.status, response.statusText)
        if (response.status < 500 || attempt === maxAttempts - 1) {
          throw error
        }
      } else {
        return await response.json() as Chat[]
      }
    } catch (error) {
      const retryable =
        error instanceof TypeError ||
        (error instanceof DOMException && error.name === "AbortError")
      if (!retryable || attempt === maxAttempts - 1) {
        throw error
      }
    } finally {
      clearTimeout(timeoutId)
    }

    await new Promise(resolve => setTimeout(resolve, 500 * (attempt + 1)))
  }

  throw new Error("Unable to load chats.")
}

async function getChatWithMessages(chatId: string) {
  const controller = new AbortController()
  const timeoutId = setTimeout(
    () => controller.abort(new DOMException("The request timed out.", "TimeoutError")),
    15_000,
  )

  try {
    const response = await fetch('/api/general/v0/chats/' + encodeURIComponent(chatId), {
      method: 'GET',
      credentials: 'same-origin',
      headers: {
        'Content-Type': "application/json; charset=UTF-8",
      },
      signal: controller.signal,
    })

    if (!response.ok) {
      if (response.status === 404) {
        throw new Response("Chat not found.", { status: 404 })
      }
      throw new RequestError(response.status, response.statusText)
    }

    return await response.json() as ChatWithMessages
  } catch (error) {
    if (controller.signal.aborted) {
      throw new Error("Loading this conversation timed out after 15 seconds. Please try again.")
    }
    throw error
  } finally {
    clearTimeout(timeoutId)
  }
}

async function getChatFile(chatId: string, filename: string, signal?: AbortSignal) {
  const response = await fetch(
    `/api/general/v0/chats/${encodeURIComponent(chatId)}/files/${encodeURIComponent(filename)}`,
    {
      credentials: 'same-origin',
      signal,
    },
  )
  if (!response.ok) {
    throw new RequestError(response.status, response.statusText)
  }
  return response.text()
}

function getChatFileDownloadUrl(chatId: string, filename: string) {
  return `/api/general/v0/chats/${encodeURIComponent(chatId)}/files/${encodeURIComponent(filename)}?download=1`
}

async function saveChatWithMessages(chatId: string, conversation: Message[], chatName?: string) {
  const payload = { conversation, ...(chatName ? { chat_name: chatName } : {}) }
  return fetch('/api/general/v0/chats/' + chatId, {
    method: 'PATCH',
    credentials: 'same-origin',
    body: JSON.stringify(payload),
    headers: {
      'Content-Type': "application/json; charset=UTF-8",
    },
  })

}

async function chatMutation(url: string, init: RequestInit) {
  const controller = new AbortController()
  const timeoutId = setTimeout(
    () => controller.abort(new DOMException("The request timed out.", "TimeoutError")),
    30_000,
  )
  try {
    return await fetch(url, { ...init, signal: controller.signal })
  } catch (error) {
    if (controller.signal.aborted) {
      throw new Error("The request timed out after 30 seconds. Please try again.")
    }
    throw error
  } finally {
    clearTimeout(timeoutId)
  }
}

async function deleteChat(chat: Chat) {
  return chatMutation('/api/general/v0/chats/' + encodeURIComponent(chat.id), {
    credentials: 'same-origin',
    method: 'DELETE',
  })
}

async function renameChat(chatId: string, chatName: string) {
  return chatMutation('/api/general/v0/chats/' + encodeURIComponent(chatId), {
    method: 'PATCH',
    credentials: 'same-origin',
    body: JSON.stringify({ chat_name: chatName }),
    headers: {
      'Content-Type': "application/json; charset=UTF-8",
    },
  })
}

type MessageFeedback = {
  rating: 1 | -1
  timestamp: string
}

async function saveMessageFeedback(
  chatId: string,
  messageIndex: number,
  rating: 1 | -1,
): Promise<MessageFeedback> {
  const response = await fetch(
    `/api/general/v0/chats/${encodeURIComponent(chatId)}/message-feedback`,
    {
      method: 'POST',
      credentials: 'same-origin',
      body: JSON.stringify({ message_index: messageIndex, rating }),
      headers: { 'Content-Type': 'application/json; charset=UTF-8' },
    },
  )
  if (!response.ok) {
    throw new RequestError(response.status, response.statusText)
  }
  return response.json() as Promise<MessageFeedback>
}

/**
 * Phase 48.A — resolve an in-flight HITL approval from the chat UI.
 *
 * The inline approval card calls this helper with `confirmed: true` or
 * `false`. The decision applies to one chat-scoped, argument-bound request.
 *
 * Resolve the pending approval in chat-service before resuming the turn.
 */
async function resolveApproval(
  taskId: string,
  choice: boolean | ChatApprovalChoice,
): Promise<{ resolved: boolean; status: number }> {
  const normalizedChoice = typeof choice === "boolean"
    ? (choice ? "once" : "deny")
    : choice
  const decision = normalizedChoice === "deny" ? "reject" : "approve"
  const scope = normalizedChoice === "chat" ? "?allow_all_in_chat=true" : ""
  const response = await fetch(`/api/hitl/${encodeURIComponent(taskId)}/${decision}${scope}`, {
    method: "POST",
    credentials: "same-origin",
  })
  return { resolved: response.ok, status: response.status }
}

async function cancelChatAnswer(chatId: string): Promise<void> {
  const response = await fetch(
    `/api/general/v0/chats/${encodeURIComponent(chatId)}/cancel`,
    {
      method: 'POST',
      credentials: 'same-origin',
    },
  )
  // The invoke request is aborted at the same time as this request is sent.
  // The server may clean up the active-turn lock first, in which case cancel
  // correctly responds 409 because there is nothing left to cancel. Treat that
  // race as an already-stopped turn rather than showing a misleading failure.
  if (!response.ok && response.status !== 409) {
    throw new RequestError(response.status, response.statusText)
  }
}

async function cancelActiveChatTurn(chatId: string): Promise<boolean> {
  const cancelResponse = await fetch(
    `/api/general/v0/chats/${encodeURIComponent(chatId)}/cancel`,
    { method: "POST", credentials: "same-origin" },
  )
  // It may have completed between the conflict response and this action.
  if (!cancelResponse.ok && cancelResponse.status !== 409) {
    throw new RequestError(cancelResponse.status, cancelResponse.statusText)
  }

  const statusUrl = `/api/general/v0/chats/${encodeURIComponent(chatId)}/active`
  for (let attempt = 0; attempt < 60; attempt++) {
    const statusResponse = await fetch(statusUrl, { credentials: "same-origin" })
    if (!statusResponse.ok) {
      throw new RequestError(statusResponse.status, statusResponse.statusText)
    }
    const status = await statusResponse.json() as { active?: unknown }
    if (status.active !== true) return true
    await new Promise((resolve) => window.setTimeout(resolve, 500))
  }
  return false
}

async function getChatTurnStatus(chatId: string): Promise<boolean> {
  const response = await fetch(
    `/api/general/v0/chats/${encodeURIComponent(chatId)}/active`,
    { credentials: "same-origin" },
  )
  if (!response.ok) {
    throw new RequestError(response.status, response.statusText)
  }
  const status = await response.json() as { active?: unknown }
  return status.active === true
}

export default chatCompletion
export {
  newChat,
  getChats,
  getChatWithMessages,
  getChatFile,
  getChatFileDownloadUrl,
  saveChatWithMessages,
  deleteChat,
  renameChat,
  saveMessageFeedback,
  resolveApproval,
  cancelChatAnswer,
  cancelActiveChatTurn,
  getChatTurnStatus,
}
